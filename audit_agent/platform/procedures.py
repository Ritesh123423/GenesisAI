"""Deterministic, evidence-scoped execution for audit procedures."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from audit_agent.platform.services import EvidenceService, _parse_docx_text
from audit_agent.tools.analyzer import audit_sample, detect_anomalies, detect_duplicates, profile_dataset
from audit_agent.tools.cleaner import clean_dataset, normalize_column_name, parse_currency_or_number
from audit_agent.tools.document_classifier import classify_document
from audit_agent.tools.parser import parse_tabular_file
from audit_agent.tools.pdf_reader import extract_audit_fields_from_text, read_document


class ProcedureExecutionError(Exception):
    """An expected procedure error with an HTTP status for the API boundary."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _normalize_canonical_numbers(value: Any) -> Any:
    """Normalize JSON numbers so integral floats survive browser round trips."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Non-finite numbers are not valid procedure results.")
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {key: _normalize_canonical_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_canonical_numbers(item) for item in value]
    return value


def canonical_result_json(result: Any) -> bytes:
    """Return stable JSON bytes for a deterministic procedure result."""
    normalized = _normalize_canonical_numbers(result)
    return json.dumps(normalized, sort_keys=True, default=str, allow_nan=False).encode("utf-8")


def canonical_result_hash(result: Any) -> str:
    return hashlib.sha256(canonical_result_json(result)).hexdigest()


class DeterministicProcedureRunner:
    """Run the existing deterministic engines over explicitly authorized evidence."""

    ALIASES = {
        "profile": "profile_dataset",
        "duplicates": "detect_duplicates",
        "anomalies": "detect_anomalies",
        "sampling": "audit_sample",
        "pdf": "document_extraction",
        "read_pdf": "document_extraction",
    }
    PROCEDURES = {
        "profile_dataset": {"engine": "profile_dataset", "inputs": 1, "parameters": set()},
        "detect_duplicates": {"engine": "detect_duplicates", "inputs": 1, "parameters": {"key_fields"}},
        "detect_anomalies": {"engine": "detect_anomalies", "inputs": 1,
                             "parameters": {"amount_field", "date_field"}},
        "audit_sample": {"engine": "audit_sample", "inputs": 1,
                         "parameters": {"method", "sample_size", "amount_field"}},
        "document_extraction": {"engine": "read_document", "inputs": 1, "parameters": set()},
    }
    TABULAR_EXTENSIONS = {".csv", ".tsv", ".json", ".jsonl", ".xlsx", ".xlsm", ".xls", ".xlsb"}
    DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
    MAX_DETAIL_ROWS = 100

    def __init__(self, evidence: EvidenceService) -> None:
        self.evidence = evidence
        self.db = evidence.db

    @staticmethod
    def _now() -> str:
        return datetime.now(tz=timezone.utc).isoformat()

    def _safe_error(self, message: str) -> str:
        return str(message).replace(str(self.evidence.storage_root), "[evidence storage]")[:500]

    @staticmethod
    def _column(columns: list[str], aliases: tuple[str, ...]) -> str | None:
        normalized = [(name, normalize_column_name(str(name))) for name in columns]
        for alias in aliases:
            for original, value in normalized:
                if value == alias:
                    return original
        for alias in aliases:
            for original, value in normalized:
                if re.search(r"(?:^|_)" + re.escape(alias) + r"(?:_|$)", value):
                    return original
        return None

    @staticmethod
    def _resolve_column(columns: list[str], requested: str) -> str | None:
        if requested in columns:
            return requested
        target = normalize_column_name(requested)
        return next((str(column) for column in columns if normalize_column_name(str(column)) == target), None)

    @staticmethod
    def _truncate_result(procedure_id: str, result: dict[str, Any]) -> dict[str, Any]:
        result = dict(result)
        if procedure_id == "detect_duplicates":
            groups = result.get("duplicates") or []
            result["duplicate_group_count"] = result.get("duplicate_group_count", len(groups))
            result["duplicates"] = groups[:DeterministicProcedureRunner.MAX_DETAIL_ROWS]
            result["details_truncated"] = len(groups) > DeterministicProcedureRunner.MAX_DETAIL_ROWS
            for group in result["duplicates"]:
                rows = group.get("rows") or []
                group["rows"] = rows[:20]
                group["rows_truncated"] = len(rows) > 20
        elif procedure_id == "detect_anomalies":
            for key in ("outliers", "round_thousand_amounts", "negative_amounts", "weekend_postings"):
                rows = result.get(key)
                if isinstance(rows, list):
                    result[key] = rows[:DeterministicProcedureRunner.MAX_DETAIL_ROWS]
                    if len(rows) > DeterministicProcedureRunner.MAX_DETAIL_ROWS:
                        result.setdefault("details_truncated", {})[key] = True
        return result

    def _log(self, user: dict[str, Any], engagement: dict[str, Any], run_id: str,
             procedure_id: str, engine: str, status: str, evidence_ids: list[str],
             details: dict[str, Any] | None = None) -> None:
        payload = {"procedure_id": procedure_id, "engine": engine, "status": status,
                   "evidence_ids": evidence_ids, **(details or {})}
        self.db.log_event(
            actor_id=user["id"], actor_role=user["role"], org_id=engagement["org_id"],
            engagement_id=engagement["id"], action="procedure_run_" + status.lower(),
            target_type="procedure_run", target_id=run_id, details=payload,
            is_client_visible=False,
        )

    def _load_evidence(self, user: dict[str, Any], engagement_id: str,
                       evidence_id: str, allowed_extensions: set[str]) -> tuple[dict[str, Any], Path]:
        if not isinstance(evidence_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", evidence_id):
            raise ProcedureExecutionError(400, "An evidence ID is invalid.")
        try:
            item = self.evidence.get_evidence(evidence_id, user)
        except PermissionError:
            raise ProcedureExecutionError(403, "Evidence is outside your engagement access.")
        if not item:
            raise ProcedureExecutionError(404, "Evidence not found.")
        if item.get("engagement_id") != engagement_id:
            raise ProcedureExecutionError(403, "Every evidence file must belong to this engagement.")
        if item.get("processing_status") == "RETIRED":
            raise ProcedureExecutionError(422, "Retired evidence cannot be used in a procedure.")
        if item.get("processing_status") == "FAILED":
            detail = self._safe_error(str(item.get("validation_error") or "No usable content was extracted."))[:300]
            raise ProcedureExecutionError(422, "Evidence failed upload validation: " + detail)
        extension = str(item.get("extension") or "").lower()
        if extension not in allowed_extensions:
            supported = ", ".join(sorted(ext.lstrip(".") for ext in allowed_extensions))
            raise ProcedureExecutionError(415, f"This procedure accepts {supported} evidence, not {extension or 'an unknown format'}.")
        try:
            path = Path(item["stored_path"]).resolve(strict=True)
            root = (self.evidence.storage_root / str(item["org_id"]) / engagement_id).resolve(strict=True)
            path.relative_to(root)
        except (KeyError, OSError, ValueError):
            raise ProcedureExecutionError(422, "The evidence file is unavailable or outside secure engagement storage.")
        if not path.is_file() or path.suffix.lower() != extension:
            raise ProcedureExecutionError(422, "The stored evidence file does not match its recorded format.")
        return item, path

    def _read_document(self, item: dict[str, Any], path: Path) -> dict[str, Any]:
        extension = path.suffix.lower()
        if extension == ".docx":
            text = _parse_docx_text(path)
            if not text.strip():
                raise ProcedureExecutionError(422, "No readable paragraph text was extracted from the DOCX.")
            classification = classify_document(text)
            confidence = float(classification.get("confidence") or 0.0)
            return {
                "filename": item["original_filename"], "format": extension, "engine": "stdlib_docx_xml",
                "full_text": text[:100000], "pages": [], "ocr_used": False,
                "confidence": {"document_type": confidence, "overall": confidence},
                "document_type": classification.get("document_type", "unknown"),
                "extracted_fields": extract_audit_fields_from_text(text),
                "review_required": True,
                "review_reasons": ["Extracted content and classification require auditor review."],
            }
        if extension == ".txt":
            text = path.read_text(encoding="utf-8-sig")
            if not text.strip():
                raise ProcedureExecutionError(422, "The text evidence contains no readable content.")
            classification = classify_document(text)
            confidence = float(classification.get("confidence") or 0.0)
            return {
                "filename": item["original_filename"], "format": extension, "engine": "utf8_text",
                "full_text": text[:100000], "pages": [], "ocr_used": False,
                "confidence": {"document_type": confidence, "overall": confidence},
                "document_type": classification.get("document_type", "unknown"),
                "extracted_fields": extract_audit_fields_from_text(text),
                "review_required": True,
                "review_reasons": ["Extracted content and classification require auditor review."],
            }
        extracted = read_document(str(path))
        text = str(extracted.get("full_text") or "")
        if extracted.get("error") or not text.strip():
            raise ProcedureExecutionError(422, str(extracted.get("error") or "No readable content was extracted."))
        raw_confidence = extracted.get("extraction_confidence") or {}
        score = raw_confidence.get("score") if isinstance(raw_confidence, dict) else None
        overall = extracted.get("overall_confidence")
        ocr_used = extracted.get("engine") == "tesseract_ocr"
        review_reasons = []
        if ocr_used:
            review_reasons.append("OCR-derived text requires visual verification against the source.")
        if score is not None and float(score) < 0.80:
            review_reasons.append("Extraction confidence is below 0.80.")
        review_reasons.append("Verify extracted fields against the source document before relying on them.")
        pages = extracted.get("pages") if isinstance(extracted.get("pages"), list) else []
        safe_pages = [{"page": page.get("page", index + 1), "text": str(page.get("text") or "")[:20000],
                       "tables": page.get("tables") or [], "ocr": bool(page.get("ocr_lines"))}
                      for index, page in enumerate(pages) if isinstance(page, dict)]
        return {
            "filename": item["original_filename"], "format": path.suffix.lower(),
            "engine": extracted.get("engine"), "full_text": text[:100000], "pages": safe_pages[:100],
            "tables": extracted.get("tables") or [], "ocr_used": ocr_used,
            "ocr_attempted": bool(extracted.get("ocr_attempted")),
            "confidence": {"extraction": score, "document_type": extracted.get("document_type_confidence"),
                           "overall": overall},
            "document_type": extracted.get("document_type", "unknown"),
            "extracted_fields": extracted.get("extracted_fields") or {},
            "review_required": True,
            "review_reasons": list(dict.fromkeys(review_reasons)),
        }

    def run(self, user: dict[str, Any], engagement: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        run_id = uuid.uuid4().hex[:16]
        raw_id = body.get("procedure_id")
        procedure_id = self.ALIASES.get(raw_id, raw_id) if isinstance(raw_id, str) else ""
        spec = self.PROCEDURES.get(procedure_id)
        evidence_ids_raw = body.get("evidence_ids")
        evidence_ids = evidence_ids_raw if isinstance(evidence_ids_raw, list) else []
        engine = spec["engine"] if spec else ""
        try:
            if set(body) - {"procedure_id", "evidence_ids", "parameters"}:
                raise ProcedureExecutionError(400, "Only procedure_id, evidence_ids, and parameters are accepted.")
            if not spec:
                if procedure_id in {"multi_pass_reconcile", "reconciliation"}:
                    raise ProcedureExecutionError(409, "Use POST /api/reconciliation/run for bank and book reconciliation.")
                raise ProcedureExecutionError(400, "This procedure is not on the deterministic procedure allowlist.")
            if not isinstance(evidence_ids, list) or any(not isinstance(eid, str) for eid in evidence_ids):
                raise ProcedureExecutionError(400, "evidence_ids must be a list of evidence ID strings.")
            if len(evidence_ids) != spec["inputs"]:
                raise ProcedureExecutionError(400, f"{procedure_id} requires exactly {spec['inputs']} evidence file.")
            if len(set(evidence_ids)) != len(evidence_ids):
                raise ProcedureExecutionError(400, "The same evidence file cannot be supplied more than once.")
            parameters = body.get("parameters", {})
            if not isinstance(parameters, dict):
                raise ProcedureExecutionError(400, "parameters must be a JSON object.")
            unknown = set(parameters) - spec["parameters"]
            if unknown:
                raise ProcedureExecutionError(400, "Unsupported parameter(s): " + ", ".join(sorted(unknown)))

            allowed = self.DOCUMENT_EXTENSIONS if procedure_id == "document_extraction" else self.TABULAR_EXTENSIONS
            item, path = self._load_evidence(user, engagement["id"], evidence_ids[0], allowed)
            normalized_parameters: dict[str, Any] = {}
            if procedure_id == "document_extraction":
                result = self._read_document(item, path)
            else:
                parsed = parse_tabular_file(str(path))
                if parsed.get("error"):
                    raise ProcedureExecutionError(422, f"Could not parse {item['original_filename']}: {parsed['error']}")
                records = clean_dataset(parsed.get("records") or [], deduplicate=False)["cleaned_records"]
                if not records:
                    raise ProcedureExecutionError(422, f"{item['original_filename']} contains no data rows.")
                columns = list(records[0].keys())

                if procedure_id == "profile_dataset":
                    result = profile_dataset(records)
                    if not result.get("columns") or not result.get("row_count"):
                        raise ProcedureExecutionError(422, "The profiling engine returned no usable profile.")
                elif procedure_id == "detect_duplicates":
                    keys = parameters.get("key_fields")
                    if keys is None:
                        keys = [field for field in (
                            self._column(columns, ("reference", "bank_reference", "utr", "transaction_id", "invoice_number", "invoice", "voucher", "ref")),
                            self._column(columns, ("date", "transaction_date", "posting_date")),
                            self._column(columns, ("amount", "net_amount", "total", "value")),
                        ) if field]
                    if not isinstance(keys, list) or not keys or any(not isinstance(key, str) or not key.strip() for key in keys):
                        raise ProcedureExecutionError(400, "key_fields must be a non-empty list of column names.")
                    keys = list(dict.fromkeys(key.strip() for key in keys))
                    resolved_keys = [self._resolve_column(columns, key) for key in keys]
                    invalid = [key for key, resolved in zip(keys, resolved_keys) if resolved is None]
                    if invalid:
                        raise ProcedureExecutionError(400, "Unknown key field(s): " + ", ".join(invalid))
                    keys = [key for key in resolved_keys if key is not None]
                    normalized_parameters = {"key_fields": keys}
                    result = detect_duplicates(records, key_fields=keys)
                elif procedure_id == "detect_anomalies":
                    requested_amount = parameters.get("amount_field")
                    requested_date = parameters.get("date_field")
                    if requested_amount is not None and not isinstance(requested_amount, str):
                        raise ProcedureExecutionError(400, "amount_field must be a column name string.")
                    if requested_date is not None and not isinstance(requested_date, str):
                        raise ProcedureExecutionError(400, "date_field must be a column name string.")
                    amount_field = (self._resolve_column(columns, requested_amount) if isinstance(requested_amount, str)
                                    else self._column(columns, ("amount", "net_amount", "total", "value", "debit", "credit")))
                    date_field = (self._resolve_column(columns, requested_date) if isinstance(requested_date, str)
                                  else self._column(columns, ("date", "transaction_date", "posting_date")) if requested_date is None
                                  else None)
                    if not isinstance(amount_field, str):
                        raise ProcedureExecutionError(400, "amount_field must name a column in the selected evidence.")
                    if requested_date is not None and not isinstance(date_field, str):
                        raise ProcedureExecutionError(400, "date_field must name a column in the selected evidence.")
                    if not any(parse_currency_or_number(row.get(amount_field)) is not None for row in records):
                        raise ProcedureExecutionError(422, f"No numeric values were found in '{amount_field}'.")
                    normalized_parameters = {"amount_field": amount_field, "date_field": date_field}
                    result = detect_anomalies(records, amount_field=amount_field, date_field=date_field)
                elif procedure_id == "audit_sample":
                    method = parameters.get("method", "monetary_unit")
                    sample_size = parameters.get("sample_size", 25)
                    requested_amount = parameters.get("amount_field")
                    if not isinstance(method, str):
                        raise ProcedureExecutionError(400, "method must be a string.")
                    if requested_amount is not None and not isinstance(requested_amount, str):
                        raise ProcedureExecutionError(400, "amount_field must be a column name string.")
                    amount_field = (self._resolve_column(columns, requested_amount) if isinstance(requested_amount, str)
                                    else self._column(columns, ("amount", "net_amount", "total", "value")))
                    if method not in {"random", "monetary_unit"}:
                        raise ProcedureExecutionError(400, "method must be 'random' or 'monetary_unit'.")
                    if isinstance(sample_size, bool) or not isinstance(sample_size, int) or not 1 <= sample_size <= 500:
                        raise ProcedureExecutionError(400, "sample_size must be an integer from 1 to 500.")
                    if method == "monetary_unit":
                        if not isinstance(amount_field, str) or amount_field not in columns:
                            raise ProcedureExecutionError(400, "amount_field must name a numeric column for monetary-unit sampling.")
                        if not any(parse_currency_or_number(row.get(amount_field)) is not None for row in records):
                            raise ProcedureExecutionError(422, f"No numeric values were found in '{amount_field}'.")
                    normalized_parameters = {"method": method, "sample_size": sample_size,
                                             "amount_field": amount_field, "seed": 42}
                    result = audit_sample(records, method=method, sample_size=sample_size,
                                          amount_field=amount_field or "amount", seed=42)
                else:  # guarded by the allowlist
                    raise ProcedureExecutionError(400, "This procedure is not supported.")

                if not isinstance(result, dict) or result.get("error"):
                    detail = result.get("error") if isinstance(result, dict) else "invalid result"
                    raise ProcedureExecutionError(422, f"{engine} failed: {detail or 'no valid result returned'}")
                result = self._truncate_result(procedure_id, result)

            evidence_ref = {"id": item["id"], "filename": item["original_filename"],
                            "format": item["extension"], "sha256": item["sha256"]}
            payload = {
                "id": run_id, "status": "COMPLETED", "procedure_id": procedure_id,
                "engine": engine, "engagement_id": engagement["id"], "evidence": [evidence_ref],
                "parameters": normalized_parameters, "result": result,
                "review_required": bool(result.get("review_required", True)),
                "created_at": self._now(),
                "export": {"available": False, "message": "This procedure returns structured JSON. Create and export a workpaper separately."},
            }
            result_hash = canonical_result_hash(payload["result"])
            payload["result_hash"] = result_hash
            self._log(user, engagement, run_id, procedure_id, engine, "COMPLETED", [item["id"]],
                      {"result_hash": result_hash, "review_required": payload["review_required"]})
            return payload
        except ProcedureExecutionError as exc:
            message = self._safe_error(exc.message)
            self._log(user, engagement, run_id, procedure_id, engine, "FAILED", evidence_ids,
                      {"error": message, "http_status": exc.status})
            raise ProcedureExecutionError(exc.status, message)
        except Exception as exc:
            message = self._safe_error(f"{procedure_id or 'Procedure'} execution failed: {str(exc)}")
            self._log(user, engagement, run_id, procedure_id, engine, "FAILED", evidence_ids,
                      {"error": message, "http_status": 422})
            raise ProcedureExecutionError(422, message)
