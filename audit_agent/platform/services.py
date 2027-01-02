"""Domain services for Evidence, Reconciliation, Exceptions, and Workpapers."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from audit_agent.platform.db import PlatformDB
from audit_agent.platform import archives
from audit_agent.platform.auth import AuthService
from audit_agent.tools import formats
from audit_agent.tools.analyzer import custom_reconcile, multi_pass_reconcile
from audit_agent.tools.cleaner import clean_dataset
from audit_agent.tools.document_intelligence import read_document_intelligence, read_mail
from audit_agent.tools.format_detection import detect_format
from audit_agent.tools.parser import parse_tabular_file
from audit_agent.tools.pdf_reader import extract_audit_fields_from_text, pages_note, read_document, read_pdf, shortened, used_ocr
from audit_agent.tools.document_classifier import classify_document
from audit_agent.tools.reporter import generate_excel_workpaper, generate_pdf_report
from audit_agent.tools.ppt_reporter import generate_reconciliation_pptx
from audit_agent.tools.party_reconciliation import analyze_vendor_purchase_sources

ALLOWED_EXTENSIONS = formats.UPLOAD
MAX_UPLOAD_BYTES = 33 * 1024 * 1024  # 33 MB (aligned with the API and UI limits)


def _safe_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "uploaded_file"


def _parse_docx_text(path: Path) -> str:
    """Extract paragraph text from a .docx file using stdlib zipfile + xml."""
    import xml.etree.ElementTree as ET
    import zipfile

    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        root = ET.fromstring(zf.read("word/document.xml"))
        texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
        return "\n".join(texts)


def document_text(path: Path) -> str:
    """The words of a document that has no pages of its own: Word, slides, text, a web page, an email."""
    if path.suffix.lower() == ".docx":
        return _parse_docx_text(path)
    result = read_document_intelligence(path)
    if result.metadata.extraction_status in ("FAILED", "UNSUPPORTED"):
        raise ValueError(next((w.message for w in result.warnings if w.severity == "error"), "No readable text was found in the file."))
    return result.source_text


class EvidenceService:
    """Immutable, versioned evidence ingestion, validation, and preview."""

    def __init__(self, db: PlatformDB, storage_root: str | Path = "./audit_output/evidence") -> None:
        self.db = db
        self.storage_root = Path(storage_root).expanduser().resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)

    def _require_engagement_access(self, user: dict[str, Any], engagement_id: str) -> dict[str, Any]:
        engagement = self.db.get_engagement(engagement_id)
        if not engagement:
            raise ValueError("Engagement not found")
        if not AuthService(self.db).can_access_engagement(user, engagement_id):
            raise PermissionError("You do not have access to this engagement's evidence")
        return engagement

    def ingest_file(
        self,
        *,
        user: dict[str, Any],
        engagement_id: str,
        filename: str,
        raw_bytes: bytes,
        category: str = "General Evidence",
        request_id: str | None = None,
        archive: dict[str, str] | None = None,
        room: archives.Room | None = None,
    ) -> dict[str, Any]:
        """Keep one file as evidence. The files inside a zip and the attachments of an email become evidence of their own, each naming
        the file it came in; ``room`` is what one upload may still unpack."""
        eng = self._require_engagement_access(user, engagement_id)
        safe_name = _safe_filename(filename)
        ext = Path(safe_name).suffix.lower()
        if formats.reason(ext):
            raise ValueError(formats.refusal(ext))
        if len(raw_bytes) == 0 or len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError(f"File size must be between 1 byte and {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")

        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        dest_dir = self.storage_root / eng["org_id"] / engagement_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        eid = uuid.uuid4().hex[:12]
        stored_path = dest_dir / f"{eid}_{safe_name}"
        with self.db.connect() as db:  # the same bytes already kept for this engagement: keep one copy
            same = db.execute("SELECT stored_path FROM evidence_items WHERE engagement_id=? AND sha256=?",
                              (engagement_id, sha256)).fetchall()
        kept = next((Path(r["stored_path"]) for r in same if Path(r["stored_path"]).is_file() and Path(r["stored_path"]).suffix.lower() == ext
                     and Path(r["stored_path"]).resolve().is_relative_to(dest_dir.resolve())
                     and hashlib.sha256(Path(r["stored_path"]).read_bytes()).hexdigest() == sha256), None)
        if kept:
            stored_path = kept
        else:
            stored_path.write_bytes(raw_bytes)

        with self.db.connect() as db:
            dup = db.execute(
                "SELECT id FROM evidence_items WHERE engagement_id=? AND sha256=? LIMIT 1",
                (engagement_id, sha256),
            ).fetchone()
            duplicate_of = dup["id"] if dup else None
            ver_row = db.execute(
                "SELECT COALESCE(MAX(version), 0) FROM evidence_items WHERE engagement_id=? AND original_filename=?",
                (engagement_id, safe_name),
            ).fetchone()
            version = int(ver_row[0]) + 1

        meta: dict[str, Any] = {}
        proc_status = "PARSED"
        val_error = ""
        try:
            if formats.kind(ext) in ("archive", "email"):
                room = room or archives.Room()
                if formats.kind(ext) == "archive":
                    inside = archives.unpack(raw_bytes, ALLOWED_EXTENSIONS - {".zip"}, room)
                    meta = {"source_kind": "archive"}
                else:
                    mail = read_mail(raw_bytes, ext)
                    deepest = room.depth >= archives.MAX_DEPTH - 1   # a zip or an email in here would be opened no further
                    inside = archives.attachments(mail.attachments, ALLOWED_EXTENSIONS - (formats.CONTAINERS if deepest else frozenset()), room)
                    inside.left_out += [(n, "it is damaged and could not be taken out of the email") for n in mail.unreadable]
                    meta = {"source_kind": "email", "document_type": "email", "document_label": "Email", "document_category": "correspondence",
                            "document_type_confidence": 1.0, "char_count": len(mail.body), "email": {k.lower(): v for k, v in mail.headers.items()},
                            "small_pictures": mail.pictures}
                meta |= {"members": [], "left_out": [{"name": n, "reason": why} for n, why in inside.left_out]}
                room.depth += 1
                for name, path, content in inside.files:
                    member = self.ingest_file(user=user, engagement_id=engagement_id, filename=name, raw_bytes=content, category=category,
                                              archive={"id": eid, "name": safe_name, "path": path}, room=room)
                    meta["members"].append({"id": member["id"], "name": member["original_filename"], "path": path,
                                            "processing_status": member["processing_status"]})
                room.depth -= 1
                if ext == ".zip" and not meta["members"]:
                    proc_status = "FAILED"
                    val_error = "No file in the zip can be used" + (": " + "; ".join(f"{n}: {why}" for n, why in inside.left_out[:10]) if inside.left_out else "; it is empty") + "."
            elif formats.kind(ext) == "tabular":
                parsed = parse_tabular_file(str(stored_path), max_rows=50)
                if "error" in parsed:
                    proc_status = "FAILED"
                    val_error = parsed["error"]
                else:
                    meta = {
                        "columns": parsed.get("columns", []),
                        "sample_row_count": parsed.get("row_count", 0),
                        "sheet_name": parsed.get("sheet_name", ""),
                        "header_row": parsed.get("header_row", ""),
                    }
            elif ext == ".pdf":
                pdf = read_pdf(str(stored_path))
                # Auto-identify the document (bank statement, rent agreement,
                # invoice, ...) so the evidence register shows what each PDF is
                # and the agent can route it without a human saying so.
                meta = {
                    "total_pages": pdf.get("total_pages", 1),
                    "engine": pdf.get("engine", ""),
                    "document_type": pdf.get("document_type", "unknown"),
                    "document_label": pdf.get("document_label", "Unidentified"),
                    "document_category": pdf.get("document_category", "unknown"),
                    "document_type_confidence": pdf.get("document_type_confidence", 0.0),
                    "extraction_confidence": (pdf.get("extraction_confidence") or {}).get("score"),
                    "overall_confidence": pdf.get("overall_confidence"),
                    "ocr_used": used_ocr(pdf),
                    "ocr_pages": pdf.get("ocr_pages") or [],
                    "pages_not_read": pdf.get("pages_not_read") or [],
                    "matched_terms": (pdf.get("classification") or {}).get("matched_terms", [])[:8],
                }
                if pdf.get("error") or not str(pdf.get("full_text") or "").strip():
                    proc_status = "FAILED"
                    val_error = pdf.get("error") or "No readable text was extracted from the PDF."
            elif formats.kind(ext) == "image":
                # A scanned image is a document too: OCR it and identify it just
                # like a scanned PDF, so an uploaded photo of an invoice or
                # agreement is recognised rather than left as an opaque blob.
                img = read_document(str(stored_path))
                meta = {
                    "source_kind": "image",
                    "engine": img.get("engine", ""),
                    "document_type": img.get("document_type", "unknown"),
                    "document_label": img.get("document_label", "Unidentified"),
                    "document_category": img.get("document_category", "unknown"),
                    "document_type_confidence": img.get("document_type_confidence", 0.0),
                    "extraction_confidence": (img.get("extraction_confidence") or {}).get("score"),
                    "overall_confidence": img.get("overall_confidence"),
                    "ocr_used": True,
                    "matched_terms": (img.get("classification") or {}).get("matched_terms", [])[:8],
                }
                if img.get("error"):
                    meta["ocr_note"] = img["error"]
                if img.get("error") or not str(img.get("full_text") or "").strip():
                    proc_status = "FAILED"
                    val_error = img.get("error") or "OCR did not extract readable text from the image."
            else:
                txt = document_text(stored_path)
                classification = classify_document(txt)
                meta = {
                    "char_count": len(txt),
                    "document_type": classification["document_type"],
                    "document_label": classification["label"],
                    "document_category": classification["category"],
                    "document_type_confidence": classification["confidence"],
                    "matched_terms": classification["matched_terms"][:8],
                }
                if not txt.strip():
                    proc_status = "FAILED"
                    val_error = f"No readable text was extracted from the {ext[1:].upper()} file."
        except Exception as exc:
            proc_status = "FAILED"
            val_error = str(exc)
        if proc_status == "FAILED":   # an old Word file named .docx, a web page named .xls: say what it is, not that a parser stumbled
            found = detect_format(stored_path, ext)
            really = str(found["detected"])
            if really in formats.SAVE_AS:
                val_error = f"The file is named {ext} but its content is {really}: {formats.reason(really)}."
            elif not found["matches_extension"] and really in formats.UPLOAD and really != ".txt":
                val_error = f"The file is named {ext} but its content is {really}: please save it again as a real {ext} file, or rename it to {really}, and upload it. ({val_error})"
        if archive:
            meta["from_archive"] = archive

        now = self.db.now()
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO evidence_items(id, engagement_id, org_id, original_filename, stored_path, sha256, size_bytes, "
                "extension, category, version, duplicate_of, processing_status, validation_error, metadata_json, uploaded_by, uploaded_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    eid, engagement_id, eng["org_id"], safe_name, str(stored_path), sha256, len(raw_bytes),
                    ext, category, version, duplicate_of, proc_status, val_error, json.dumps(meta), user["id"], now,
                ),
            )

        if request_id:
            self.db.update_document_request_status(request_id, "UPLOADED")

        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=eng["org_id"], engagement_id=engagement_id,
            action="evidence_uploaded", target_type="evidence", target_id=eid,
            details={"filename": safe_name, "version": version, "sha256": sha256, "status": proc_status},
            is_client_visible=True,
        )
        return self.get_evidence(eid, user)  # type: ignore[return-value]

    def get_evidence(self, evidence_id: str, user: dict[str, Any]) -> dict[str, Any] | None:
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM evidence_items WHERE id=?", (evidence_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            self._require_engagement_access(user, d["engagement_id"])
            d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
            return d

    def list_evidence(self, engagement_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
        self._require_engagement_access(user, engagement_id)
        with self.db.connect() as db:
            rows = db.execute(
                "SELECT * FROM evidence_items WHERE engagement_id=? AND processing_status!='RETIRED' "
                "ORDER BY uploaded_at DESC",
                (engagement_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
                out.append(d)
            return out

    def load_records(self, evidence_id: str, user: dict[str, Any], clean: bool = True) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        item = self.get_evidence(evidence_id, user)
        if not item:
            raise ValueError(f"Evidence not found: {evidence_id}")
        parsed = parse_tabular_file(item["stored_path"])
        if "error" in parsed:
            raise ValueError(parsed["error"])
        records = parsed["records"]
        if clean:
            records = clean_dataset(records, deduplicate=False)["cleaned_records"]
        return item, records

    def preview_evidence(self, evidence_id: str, user: dict[str, Any], max_rows: int = 25) -> dict[str, Any]:
        item = self.get_evidence(evidence_id, user)
        if not item:
            raise ValueError("Evidence not found")
        ext = item["extension"]
        if formats.kind(ext) == "archive":
            meta = item.get("metadata") or {}
            lines = [f"{m['path']}" for m in meta.get("members", [])] + [f"{m['name']} (not used: {m['reason']})" for m in meta.get("left_out", [])]
            return {"id": item["id"], "filename": item["original_filename"], "type": "archive", "text": "\n".join(lines), "members": meta.get("members", []),
                    "left_out": meta.get("left_out", [])}
        if formats.kind(ext) == "tabular":
            parsed = parse_tabular_file(item["stored_path"], max_rows=max_rows)
            return {"id": item["id"], "filename": item["original_filename"], "type": "tabular", **parsed}
        if ext == ".pdf":
            pdf = read_pdf(item["stored_path"])
            pages = pdf.get("pages") if isinstance(pdf.get("pages"), list) else []
            score = (pdf.get("extraction_confidence") or {}).get("score")
            ocr_used = used_ocr(pdf)
            shown = shortened(pdf.get("full_text", ""))
            shown["warnings"] += pages_note(pdf)
            review_required = bool(shown["warnings"] or ocr_used or (score is not None and float(score) < 0.80))
            page_confidences = []
            for index, page in enumerate(pages[:100]):
                if not isinstance(page, dict):
                    continue
                weights = [max(1, len(str(word.get("text") or ""))) for line in page.get("ocr_lines", [])
                           for word in line.get("words", []) if float(word.get("confidence", -1) or -1) >= 0]
                values = [float(word.get("confidence", 0) or 0) / 100 for line in page.get("ocr_lines", [])
                          for word in line.get("words", []) if float(word.get("confidence", -1) or -1) >= 0]
                conf = round(sum(v * w for v, w in zip(values, weights)) / sum(weights), 3) if weights else None
                page_confidences.append({"page": page.get("page", index + 1), "score": conf,
                                         "method": "tesseract_word_confidence" if conf is not None else "unavailable"})
            return {
                "id": item["id"], "filename": item["original_filename"], "type": "pdf",
                "text": pdf.get("full_text", "")[:4000], **shown,
                "ocr_pages": pdf.get("ocr_pages") or [], "pages_not_read": pdf.get("pages_not_read") or [],
                "pages": [{"page": p.get("page", i + 1), "text": str(p.get("text") or "")[:20000],
                           "tables": p.get("tables") or [], "ocr": bool(p.get("ocr_lines")),
                           "confidence": next((x["score"] for x in page_confidences if x["page"] == p.get("page", i + 1)), None)}
                          for i, p in enumerate(pages[:100]) if isinstance(p, dict)],
                "page_confidences": page_confidences,
                "ocr_used": ocr_used, "ocr_attempted": bool(pdf.get("ocr_attempted")),
                "extraction_confidence": pdf.get("extraction_confidence"),
                "document_type": pdf.get("document_type", "unknown"),
                "document_type_confidence": pdf.get("document_type_confidence", 0.0),
                "overall_confidence": pdf.get("overall_confidence"),
                "extracted_fields": pdf.get("extracted_fields") or {},
                "review_required": True,
                "review_status": "REVIEW_REQUIRED" if review_required else "EXTRACTED_REVIEW_REQUIRED",
                "processing_status": item.get("processing_status", "UNKNOWN"),
            }
        if formats.kind(ext) in ("document", "email", "presentation") and item.get("processing_status") != "FAILED":
            txt = document_text(Path(item["stored_path"]))
            classification = classify_document(txt)
            confidence = float(classification.get("confidence") or 0.0)
            shown = shortened(txt)
            return {
                "id": item["id"], "filename": item["original_filename"], "type": ext[1:],
                "text": txt[:4000], **shown, "pages": [], "ocr_used": False,
                "page_confidences": [],
                "extraction_confidence": None, "document_type": classification.get("document_type", "unknown"),
                "document_type_confidence": confidence, "overall_confidence": confidence,
                "extracted_fields": extract_audit_fields_from_text(txt), "review_required": True,
                "review_status": "REVIEW_REQUIRED" if confidence < 0.80 or shown["text_truncated"] else "EXTRACTED_REVIEW_REQUIRED",
                "processing_status": item.get("processing_status", "UNKNOWN"),
                **{k: (item.get("metadata") or {}).get(k) for k in ("members", "left_out") if formats.kind(ext) == "email"},
            }
        return {"id": item["id"], "filename": item["original_filename"], "type": "binary"}

    def read_document_intelligence(self, evidence_id: str, user: dict[str, Any]) -> dict[str, Any]:
        """Return versioned structured extraction for evidence the user can access."""
        item = self.get_evidence(evidence_id, user)
        if not item:
            raise ValueError("Evidence not found")
        from audit_agent.tools.document_intelligence import read_document_intelligence

        result = read_document_intelligence(
            item["stored_path"], evidence_id=item["id"],
            original_filename=item["original_filename"], file_hash=item.get("sha256"),
            version=int(item["version"]) if item.get("version") is not None else None,
        )
        return result.to_dict()


class ReconciliationService:
    """Validated interactive reconciliation with one-to-one allocation, overrides, and exception creation."""

    def __init__(self, db: PlatformDB, evidence_svc: EvidenceService, output_dir: str | Path = "./audit_output") -> None:
        self.db = db
        self.evidence_svc = evidence_svc
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _folder(self, engagement_id: str) -> Path:
        """Reports of one engagement, kept apart from other clients' and engagements'."""
        engagement = self.db.get_engagement(engagement_id) or {}
        folder = self.output_dir / "reports" / str(engagement.get("org_id") or "unassigned") / engagement_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def run_reconciliation(
        self,
        *,
        user: dict[str, Any],
        engagement_id: str,
        left_evidence_id: str,
        right_evidence_id: str,
        mapping: dict[str, str],
        custom_rules: list[dict[str, Any]] | None = None,
        rules: dict[str, Any] | None = None,
        vendor_master_evidence_id: str | None = None,
        purchase_register_evidence_id: str | None = None,
        client_name: str | None = None,
    ) -> dict[str, Any]:
        engagement = self.evidence_svc._require_engagement_access(user, engagement_id)
        if user.get("role") not in {"ADMIN", "AUDITOR"}:
            raise PermissionError("Only the audit team can run engagement reconciliation")
        left_item, left_rows = self.evidence_svc.load_records(left_evidence_id, user, clean=True)
        right_item, right_rows = self.evidence_svc.load_records(right_evidence_id, user, clean=True)
        for item in (left_item, right_item):
            if item.get("engagement_id") != engagement_id or item.get("org_id") != engagement.get("org_id"):
                raise PermissionError("Both reconciliation sources must belong to the selected engagement")

        if not left_rows or not right_rows:
            raise ValueError("Both source files must contain at least one data row.")

        l_cols = set(left_rows[0].keys())
        r_cols = set(right_rows[0].keys())

        # Hard-stop validation on explicit column mappings
        for field_key, valid_cols, side in (
            ("left_ref", l_cols, "left"),
            ("left_date", l_cols, "left"),
            ("left_amount", l_cols, "left"),
            ("left_debit", l_cols, "left"),
            ("left_credit", l_cols, "left"),
            ("left_narration", l_cols, "left"),
            ("right_ref", r_cols, "right"),
            ("right_date", r_cols, "right"),
            ("right_amount", r_cols, "right"),
            ("right_debit", r_cols, "right"),
            ("right_credit", r_cols, "right"),
            ("right_narration", r_cols, "right"),
        ):
            col = mapping.get(field_key)
            if col and col not in valid_cols:
                raise ValueError(f"Invalid {side} column mapping '{col}' for {field_key}. Available: {sorted(valid_cols)}")

        if custom_rules:
            result = custom_reconcile(
                left_rows,
                right_rows,
                rules=custom_rules,
                left_amount_field=mapping.get("left_amount"),
                right_amount_field=mapping.get("right_amount"),
            )
        else:
            engine_rules = rules or {}
            for side in ("left", "right"):
                if not mapping.get(f"{side}_amount") and bool(mapping.get(f"{side}_debit")) != bool(mapping.get(f"{side}_credit")):
                    raise ValueError(f"Map both debit and credit columns for the {side} source, or map one net amount column.")
            result = multi_pass_reconcile(
                left_rows,
                right_rows,
                left_ref_field=mapping.get("left_ref"),
                right_ref_field=mapping.get("right_ref"),
                left_date_field=mapping.get("left_date"),
                right_date_field=mapping.get("right_date"),
                left_amount_field=mapping.get("left_amount"),
                right_amount_field=mapping.get("right_amount"),
                left_debit_field=mapping.get("left_debit"),
                left_credit_field=mapping.get("left_credit"),
                right_debit_field=mapping.get("right_debit"),
                right_credit_field=mapping.get("right_credit"),
                left_narration_field=mapping.get("left_narration"),
                right_narration_field=mapping.get("right_narration"),
                tolerance=float(engine_rules.get("amountTolerance", 0.01)),
                date_window_days=int(engine_rules.get("dateWindowDays", 5)),
                max_combination_size=int(engine_rules.get("maxCombinationSize", 28)),
                allow_grouped_date_totals=bool(engine_rules.get("allowGrouped", True)),
                case_insensitive_ref=bool(engine_rules.get("caseInsensitiveRef", True)),
                allow_unconfirmed_date_amount=bool(engine_rules.get("allowUnconfirmedDateAmount", True)),
            )

        if not custom_rules:
            result["report_template"] = "bank_book_reconciliation"
            result["source_metadata"] = {
                "left": {"file": left_item.get("original_filename", ""), "row_count": len(left_rows),
                         **{k: (left_item.get("metadata") or {}).get(k, "") for k in ("sheet_name", "header_row")}},
                "right": {"file": right_item.get("original_filename", ""), "row_count": len(right_rows),
                          **{k: (right_item.get("metadata") or {}).get(k, "") for k in ("sheet_name", "header_row")}},
            }
            vendor_item = vendor_rows = purchase_item = purchase_rows = None
            if vendor_master_evidence_id:
                vendor_item, vendor_rows = self.evidence_svc.load_records(vendor_master_evidence_id, user, clean=True)
                if vendor_item.get("engagement_id") != engagement_id:
                    raise ValueError("The vendor master must belong to the selected engagement.")
                result["source_metadata"]["vendor_master"] = {
                    "file": vendor_item.get("original_filename", ""), "row_count": len(vendor_rows),
                    **{k: (vendor_item.get("metadata") or {}).get(k, "") for k in ("sheet_name", "header_row")}}
            if purchase_register_evidence_id:
                purchase_item, purchase_rows = self.evidence_svc.load_records(purchase_register_evidence_id, user, clean=True)
                if purchase_item.get("engagement_id") != engagement_id:
                    raise ValueError("The purchase register must belong to the selected engagement.")
                result["source_metadata"]["purchase_register"] = {
                    "file": purchase_item.get("original_filename", ""), "row_count": len(purchase_rows),
                    **{k: (purchase_item.get("metadata") or {}).get(k, "") for k in ("sheet_name", "header_row")}}
            if vendor_rows or purchase_rows:
                result["supporting_analysis"] = analyze_vendor_purchase_sources(
                    book_rows=left_rows, bank_rows=right_rows,
                    vendor_master_rows=vendor_rows, purchase_register_rows=purchase_rows,
                    result=result,
                )
            engagement = self.db.get_engagement(engagement_id) or {}
            client_name = (client_name or engagement.get("client_name") or engagement.get("name") or "").strip()
            if client_name:
                result["client_name"] = client_name
            report_title = f"{client_name} — Bank and Book Reconciliation" if client_name else "Bank and Book Reconciliation"
            excel_info = generate_excel_workpaper(
                title=report_title, reconciliation_result=result, output_dir=str(self._folder(engagement_id)),
            )
            result["excel_workpaper"] = excel_info
            result["powerpoint_report"] = generate_reconciliation_pptx(
                title=report_title, client_name=client_name, result=result, output_dir=str(self._folder(engagement_id)),
            )

        run_id = uuid.uuid4().hex[:12]
        now = self.db.now()
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO reconciliation_runs(id, engagement_id, left_evidence_id, right_evidence_id, mapping_json, rules_json, summary_json, result_json, status, created_by, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, engagement_id, left_evidence_id, right_evidence_id,
                    json.dumps(mapping), json.dumps({"engine": rules or {}, "custom": custom_rules or []}),
                    json.dumps(result.get("summary", {})), json.dumps(result, default=str),
                    "COMPLETED", user["id"], now,
                ),
            )

        # Auto-create traceable exceptions for mismatches & unmatched items
        self._populate_exceptions(engagement_id, run_id, left_item["original_filename"], right_item["original_filename"], result)

        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=left_item["org_id"], engagement_id=engagement_id,
            action="reconciliation_executed", target_type="reconciliation_run", target_id=run_id,
            details={"summary": result.get("summary", {})}, is_client_visible=False,
        )
        return self.get_run(run_id)  # type: ignore[return-value]

    def _populate_exceptions(self, engagement_id: str, run_id: str, left_file: str, right_file: str, result: dict[str, Any]) -> None:
        now = self.db.now()
        rows_to_insert: list[tuple[Any, ...]] = []
        for m in result.get("amount_mismatches", []):
            rows_to_insert.append((
                f"EXC-{uuid.uuid4().hex[:8].upper()}", engagement_id, run_id, "Amount Mismatch",
                str(m.get("reference", "")), left_file, float(m.get("variance", 0.0)), "",
                f"Reference {m.get('reference')} matched but Book ({m.get('left_amount')}) != Bank ({m.get('right_amount')}).",
                "HIGH", "Verify bank charges, FX, or posting error.", "", "", "OPEN",
                json.dumps([{"at": now, "action": "created", "by": "system"}]), now, now,
            ))
        for u in result.get("unmatched_left", [])[:100]:
            rows_to_insert.append((
                f"EXC-{uuid.uuid4().hex[:8].upper()}", engagement_id, run_id, "Unmatched Book",
                str(next((v for k, v in u.items() if "ref" in k.lower()), "")), left_file,
                None, str(next((v for k, v in u.items() if "date" in k.lower()), "")),
                "Book transaction has no corresponding Bank Statement entry.",
                "MEDIUM", "Check for unpresented cheques or timing differences.", "", "", "OPEN",
                json.dumps([{"at": now, "action": "created", "by": "system"}]), now, now,
            ))
        if rows_to_insert:
            with self.db.connect() as db:
                db.executemany(
                    "INSERT INTO exceptions(id, engagement_id, run_id, category, source_ref, source_file, amount, txn_date, "
                    "description, severity, suggested_resolution, auditor_decision, reviewer_comments, status, history_json, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows_to_insert,
                )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM reconciliation_runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["mapping"] = json.loads(d.pop("mapping_json", "{}"))
            d["rules"] = json.loads(d.pop("rules_json", "[]"))
            d["summary"] = json.loads(d.pop("summary_json", "{}"))
            d["result"] = json.loads(d.pop("result_json", "{}"))
            return d

    def manual_match(self, *, user: dict[str, Any], run_id: str, left_index: int, right_index: int, comment: str = "") -> dict[str, Any]:
        run = self.get_run(run_id)
        if not run:
            raise ValueError("Reconciliation run not found")
        if not AuthService(self.db).can_access_engagement(user, run["engagement_id"]):
            raise PermissionError("You do not have access to this reconciliation run")
        if user.get("role") not in {"ADMIN", "AUDITOR"}:
            raise PermissionError("Manual reconciliation decisions are restricted to the audit team")
        res = run["result"]
        u_left = res.get("unmatched_left", [])
        u_right = res.get("unmatched_right", [])
        if left_index < 0 or left_index >= len(u_left) or right_index < 0 or right_index >= len(u_right):
            raise ValueError("Invalid unmatched row index")

        l_row = u_left.pop(left_index)
        r_row = u_right.pop(right_index)
        res.setdefault("pass1_reference_matches", []).append({
            "match_type": "manual_override",
            "category": f"Manual Match ({user['full_name']})",
            "left": l_row,
            "right": r_row,
            "comment": comment,
        })
        res["summary"]["unmatched_left"] = len(u_left)
        res["summary"]["unmatched_right"] = len(u_right)
        with self.db.connect() as db:
            db.execute(
                "UPDATE reconciliation_runs SET summary_json=?, result_json=? WHERE id=?",
                (json.dumps(res["summary"]), json.dumps(res, default=str), run_id),
            )
        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=None, engagement_id=run["engagement_id"],
            action="manual_reconciliation_match", target_type="reconciliation_run", target_id=run_id,
            details={"comment": comment}, is_client_visible=False,
        )
        return self.get_run(run_id)  # type: ignore[return-value]


class ExceptionService:
    """Lifecycle management for audit & reconciliation exceptions."""

    VALID_STATUSES = {"OPEN", "UNDER_REVIEW", "RESOLVED", "REJECTED", "ESCALATED"}

    def __init__(self, db: PlatformDB) -> None:
        self.db = db

    def list_exceptions(self, engagement_id: str, user: dict[str, Any], status: str = "", severity: str = "") -> list[dict[str, Any]]:
        if not AuthService(self.db).can_access_engagement(user, engagement_id):
            raise PermissionError("You do not have access to this engagement's exceptions")
        if user.get("role") not in {"ADMIN", "AUDITOR"}:
            raise PermissionError("Exception review is restricted to the audit team")
        with self.db.connect() as db:
            sql = "SELECT * FROM exceptions WHERE engagement_id=?"
            params: list[Any] = [engagement_id]
            if status:
                sql += " AND status=?"
                params.append(status.upper())
            if severity:
                sql += " AND severity=?"
                params.append(severity.upper())
            sql += " ORDER BY updated_at DESC"
            out = []
            for r in db.execute(sql, params).fetchall():
                d = dict(r)
                d["history"] = json.loads(d.pop("history_json", "[]"))
                out.append(d)
            return out

    def update_exception(
        self,
        *,
        user: dict[str, Any],
        exception_id: str,
        status: str,
        auditor_decision: str = "",
        reviewer_comments: str = "",
    ) -> dict[str, Any]:
        st = status.upper()
        if st not in self.VALID_STATUSES:
            raise ValueError(f"Invalid exception status: {status}")
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM exceptions WHERE id=?", (exception_id,)).fetchone()
            if not row:
                raise ValueError("Exception not found")
            if not AuthService(self.db).can_access_engagement(user, row["engagement_id"]):
                raise PermissionError("You do not have access to this engagement's exceptions")
            if user.get("role") not in {"ADMIN", "AUDITOR"}:
                raise PermissionError("Exception decisions are restricted to the audit team")
            hist = json.loads(row["history_json"] or "[]")
            now = self.db.now()
            hist.append({"at": now, "by": user["email"], "status": st, "decision": auditor_decision, "comments": reviewer_comments})
            db.execute(
                "UPDATE exceptions SET status=?, auditor_decision=?, reviewer_comments=?, history_json=?, updated_at=? WHERE id=?",
                (st, auditor_decision, reviewer_comments, json.dumps(hist), now, exception_id),
            )
            updated = dict(db.execute("SELECT * FROM exceptions WHERE id=?", (exception_id,)).fetchone())
            updated["history"] = json.loads(updated.pop("history_json", "[]"))
            engagement_id = row["engagement_id"]

        # Logged after the write transaction closes: log_event opens its own
        # connection, and calling it inside this one deadlocks on the write lock.
        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=None, engagement_id=engagement_id,
            action="exception_updated", target_type="exception", target_id=exception_id,
            details={"status": st, "decision": auditor_decision}, is_client_visible=False,
        )
        return updated


class WorkpaperService:
    """Formal audit workpapers with review/approval workflow and Excel/PDF export."""

    def __init__(self, db: PlatformDB, output_dir: str | Path = "./audit_output") -> None:
        self.db = db
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def create_workpaper(
        self,
        *,
        user: dict[str, Any],
        engagement_id: str,
        wp_ref: str,
        audit_area: str,
        reporting_period: str,
        objective: str,
        procedure_performed: str,
        evidence_ids: list[str] | None = None,
        results: dict[str, Any] | None = None,
        conclusion: str = "",
    ) -> dict[str, Any]:
        if not AuthService(self.db).can_access_engagement(user, engagement_id):
            raise PermissionError("You do not have access to this engagement's workpapers")
        if user.get("role") not in {"ADMIN", "AUDITOR"}:
            raise PermissionError("Only the audit team can create workpapers")
        for evidence_id in evidence_ids or []:
            with self.db.connect() as db:
                evidence = db.execute("SELECT engagement_id, org_id FROM evidence_items WHERE id=?", (evidence_id,)).fetchone()
            if not evidence or evidence["engagement_id"] != engagement_id:
                raise PermissionError("Workpaper evidence must belong to the selected engagement")
        wid = uuid.uuid4().hex[:12]
        now = self.db.now()
        hist = [{"version": 1, "at": now, "by": user["email"], "status": "DRAFT"}]
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO workpapers(id, engagement_id, wp_ref, audit_area, reporting_period, objective, procedure_performed, "
                "evidence_ids_json, results_json, exception_ids_json, conclusion, prepared_by, reviewed_by, approval_status, version, history_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    wid, engagement_id, wp_ref.strip(), audit_area.strip(), reporting_period.strip(),
                    objective.strip(), procedure_performed.strip(), json.dumps(evidence_ids or []),
                    json.dumps(results or {}, default=str), "[]", conclusion.strip(), user["id"], None,
                    "DRAFT", 1, json.dumps(hist), now, now,
                ),
            )
        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=None, engagement_id=engagement_id,
            action="workpaper_created", target_type="workpaper", target_id=wid,
            details={"wp_ref": wp_ref}, is_client_visible=False,
        )
        return self.get_workpaper(wid, user)  # type: ignore[return-value]

    def get_workpaper(self, wp_id: str, user: dict[str, Any]) -> dict[str, Any] | None:
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM workpapers WHERE id=?", (wp_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            if not AuthService(self.db).can_access_engagement(user, d["engagement_id"]):
                raise PermissionError("You do not have access to this engagement's workpapers")
            if user.get("role") not in {"ADMIN", "AUDITOR", "CLIENT"}:
                raise PermissionError("This account cannot read workpapers")
            if user.get("role") == "CLIENT" and d["approval_status"] != "APPROVED":
                raise PermissionError("This workpaper has not been released")
            d["evidence_ids"] = json.loads(d.pop("evidence_ids_json", "[]"))
            d["results"] = json.loads(d.pop("results_json", "{}"))
            d["exception_ids"] = json.loads(d.pop("exception_ids_json", "[]"))
            d["history"] = json.loads(d.pop("history_json", "[]"))
            return d

    def list_workpapers(self, engagement_id: str, user: dict[str, Any], approved_only: bool = False) -> list[dict[str, Any]]:
        if not AuthService(self.db).can_access_engagement(user, engagement_id):
            raise PermissionError("You do not have access to this engagement's workpapers")
        if user.get("role") not in {"ADMIN", "AUDITOR", "CLIENT"}:
            raise PermissionError("This account cannot read workpapers")
        if user.get("role") == "CLIENT":
            approved_only = True
        with self.db.connect() as db:
            sql = "SELECT * FROM workpapers WHERE engagement_id=?"
            if approved_only:
                sql += " AND approval_status='APPROVED'"
            sql += " ORDER BY updated_at DESC"
            rows = db.execute(sql, (engagement_id,)).fetchall()
            return [self.get_workpaper(r["id"], user) for r in rows]  # type: ignore[misc]

    def edit(self, *, user: dict[str, Any], wp: dict[str, Any], given: dict[str, str], reason: str = "") -> None:
        """Change the words of a workpaper. What stood there, who changed it, when and why goes into its history; a workpaper that was signed
        off loses that and waits for another review."""
        changed = {k: v for k, v in given.items() if v != (wp.get(k) or "")}
        if not changed:
            return
        now, version = self.db.now(), wp["version"] + 1
        status = "PENDING_REVIEW" if wp["approval_status"] == "APPROVED" else wp["approval_status"]
        entry = {"version": version, "at": now, "by": user["email"], "editor": user["id"], "action": "changed", "status": status, "reason": reason.strip(),
                 "changed": {k: {"old": wp.get(k) or "", "new": v} for k, v in changed.items()}, "note": "; ".join(x for x in (", ".join(k.replace("_", " ") for k in changed), reason.strip()) if x)}
        with self.db.connect() as db:
            db.execute(f"UPDATE workpapers SET {', '.join(f'{k}=?' for k in changed)}, approval_status=?, reviewed_by=?, version=?, history_json=?, updated_at=? WHERE id=?",
                       (*changed.values(), status, None if status == "PENDING_REVIEW" else wp["reviewed_by"], version, json.dumps([*wp["history"], entry]), now, wp["id"]))
        self.db.log_event(actor_id=user["id"], actor_role=user["role"], org_id=None, engagement_id=wp["engagement_id"], action="workpaper_edited", target_type="workpaper", target_id=wp["id"],
                          details={"wp_ref": wp["wp_ref"], "version": version, "changed": sorted(changed), "status": status}, is_client_visible=False)

    def transition(self, *, user: dict[str, Any], wp_id: str, action: str, conclusion: str | None = None) -> dict[str, Any]:
        wp = self.get_workpaper(wp_id, user)
        if not wp:
            raise ValueError("Workpaper not found")
        if user["role"] == "CLIENT":
            raise PermissionError("Clients cannot approve or modify workpapers")
        mapping = {"submit": "PENDING_REVIEW", "approve": "APPROVED", "reject": "REJECTED"}
        if action not in mapping:
            raise ValueError(f"Invalid workpaper action: {action}")
        if action in {"approve", "reject"} and user["id"] in {wp["prepared_by"], *(h.get("editor") for h in wp["history"])}:
            raise PermissionError("You prepared or changed this workpaper, so somebody else of the audit team has to review it.")
        new_status = mapping[action]
        now = self.db.now()
        new_ver = wp["version"] + 1
        hist = wp["history"] + [{"version": new_ver, "at": now, "by": user["email"], "status": new_status}]
        reviewed_by = user["id"] if action in {"approve", "reject"} else wp["reviewed_by"]
        with self.db.connect() as db:
            db.execute(
                "UPDATE workpapers SET approval_status=?, reviewed_by=?, conclusion=?, version=?, history_json=?, updated_at=? WHERE id=?",
                (new_status, reviewed_by, conclusion if conclusion is not None else wp["conclusion"], new_ver, json.dumps(hist), now, wp_id),
            )
        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=None, engagement_id=wp["engagement_id"],
            action=f"workpaper_{action}", target_type="workpaper", target_id=wp_id,
            details={"wp_ref": wp["wp_ref"], "status": new_status, "version": new_ver},
            is_client_visible=(new_status == "APPROVED"),
        )
        return self.get_workpaper(wp_id, user)  # type: ignore[return-value]

    def export_workpaper(self, wp_id: str, user: dict[str, Any], fmt: str = "xlsx") -> dict[str, Any]:
        wp = self.get_workpaper(wp_id, user)
        if not wp:
            raise ValueError("Workpaper not found")
        if user.get("role") == "CLIENT" and wp["approval_status"] != "APPROVED":
            raise PermissionError("This workpaper has not been released")
        if fmt == "pdf":
            lines = [
                f"Workpaper Ref: {wp['wp_ref']}",
                f"Audit Area: {wp['audit_area']} | Period: {wp['reporting_period']}",
                f"Status: {wp['approval_status']} (v{wp['version']})",
                f"Objective: {wp['objective']}",
                f"Procedure: {wp['procedure_performed']}",
                f"Conclusion: {wp['conclusion']}",
            ]
            return generate_pdf_report(title=f"{wp['wp_ref']} - {wp['audit_area']}", lines=lines,
                                       output_dir=str(ReconciliationService._folder(self, wp["engagement_id"])))
        rec_res = wp["results"] if "pass1_reference_matches" in wp["results"] else None
        return generate_excel_workpaper(
            title=f"{wp['wp_ref']} - {wp['audit_area']}",
            reconciliation_result=rec_res,
            findings=[{"severity": "Info", "title": wp["wp_ref"], "description": wp["conclusion"], "recommendation": wp["procedure_performed"]}],
            output_dir=str(ReconciliationService._folder(self, wp["engagement_id"])),
        )
