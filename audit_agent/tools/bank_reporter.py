"""Excel workpaper in the GenesisAI bank-book reconciliation layout."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
import re

from audit_agent.tools.cleaner import parse_currency_or_number, parse_date_iso


def _key(row: dict[str, Any], field: str | None) -> str:
    return str(row.get(field) or "") if field else ""


def _row_id(row: dict[str, Any], fallback: Any = None) -> str:
    return str(row.get("source_row", row.get("__source_row__", fallback if fallback is not None else "")))


def generate_bank_book_workpaper(
    *, title: str, result: dict[str, Any], datasets: dict[str, list[dict[str, Any]]] | None,
    output_dir: str,
) -> dict[str, Any]:
    """Export a source-traceable two-way bank/book workpaper with review schedules."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.hyperlink import Hyperlink
        from openpyxl.worksheet.table import Table, TableStyleInfo
    except ImportError:
        return {"error": "openpyxl is required to generate Excel (.xlsx) files"}

    datasets = datasets or {}
    metadata = result.get("source_metadata") or {}
    supporting = result.get("supporting_analysis") or {}
    columns = result.get("columns_used") or {}
    parameters = result.get("matching_parameters") or {}
    summary = result.get("summary") or {}
    sides = {"left": "Book", "right": "Bank"}

    def get_source(side: str) -> list[dict[str, Any]]:
        meta = metadata.get(side) or {}
        name = meta.get("dataset_name")
        if name in datasets:
            return datasets[name]
        # DB-backed runs keep classified rows in the result, so reconstruct the
        # population from the engine's mutually exclusive match/unmatched sets.
        seen: dict[str, dict[str, Any]] = {}
        key = side
        for match_name in ("pass1_reference_matches", "pass2_date_amount_matches", "pass3_amount_only_matches"):
            for match in result.get(match_name, []):
                row = match.get(key)
                if isinstance(row, dict):
                    seen.setdefault(_row_id(row), row)
        for group in result.get("grouped_matches", []):
            for row in group.get(f"{key}_records", []):
                seen.setdefault(_row_id(row), row)
        for row in result.get("unmatched_left" if side == "left" else "unmatched_right", []):
            if isinstance(row, dict):
                seen.setdefault(_row_id(row), row)
        return list(seen.values())

    raw_source_rows = {side: get_source(side) for side in sides}
    source_rows = {side: raw_source_rows[side] for side in sides}
    fields = {side: (columns.get(side) or {}) for side in sides}

    def signed(row: dict[str, Any], side: str) -> float | None:
        meta = fields[side]
        net_name = parameters.get(f"{side}_amount_field") or meta.get("amount")
        if net_name and net_name in row:
            value = parse_currency_or_number(row.get(net_name))
            if value is not None:
                tx_type = next((c for c in row if c.lower().replace("_", " ") in {"type of transaction", "transaction type"}), None)
                if side == "left" and tx_type:
                    kind = str(row.get(tx_type) or "").lower()
                    if any(k in kind for k in ("payment", "withdraw", "debit")): return -abs(value)
                    if any(k in kind for k in ("receipt", "deposit", "credit")): return abs(value)
                return round(value, 2)
        debit = parameters.get(f"{side}_debit_field")
        credit = parameters.get(f"{side}_credit_field")
        if not debit:
            debit = next((c for c in row if re.search(r"(^|[_ ])(debit|withdrawal|paid out)([_ ]|$)", c.lower())), None)
        if not credit:
            credit = next((c for c in row if re.search(r"(^|[_ ])(credit|deposit|received|paid in)([_ ]|$)", c.lower())), None)
        d = parse_currency_or_number(row.get(debit)) if debit else None
        c = parse_currency_or_number(row.get(credit)) if credit else None
        if d is not None or c is not None:
            if side == "left" and parameters.get("left_debit_is_incoming", True):
                return round((d or 0.0) - (c or 0.0), 2)
            return round((c or 0.0) - (d or 0.0), 2)
        return None

    parsed_dates: dict[Any, str] = {}

    def date_text(row: dict[str, Any], side: str) -> str:
        value = row.get(fields[side].get("date")) if fields[side].get("date") else None
        try:
            if value not in parsed_dates:
                parsed_dates[value] = parse_date_iso(value) or str(value or "")
            return parsed_dates[value]
        except TypeError:  # an unhashable cell value is parsed directly
            return parse_date_iso(value) or str(value or "")

    def ref_text(row: dict[str, Any], side: str) -> str:
        field = fields[side].get("ref")
        value = str(row.get(field) or "").strip() if field else ""
        if value and value.lower() not in {"nan", "none", "null", "n/a", "na", "-", "—"}:
            return value
        narr = str(row.get(fields[side].get("narration")) or "") if fields[side].get("narration") else ""
        tokens = re.findall(r"(?i)(?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{6,}", narr)
        if tokens:
            return max(tokens, key=lambda token: (any(ch.isalpha() for ch in token), len(token)))
        return voucher_text(row, side) if side == "left" else value

    def party_text(row: dict[str, Any], side: str) -> str:
        if side == "left":
            field = next((c for c in row if re.search(r"vendor.*customer|customer.*vendor|party.*name|vendor.*name|customer.*name", c.lower())), None)
        else:
            field = next((c for c in row if re.search(r"party.*name|beneficiary|counterparty", c.lower())), None)
        return str(row.get(field) or "") if field else ""

    def voucher_text(row: dict[str, Any], side: str) -> str:
        if side != "left": return ""
        field = next((c for c in row if re.search(r"voucher|vch_no|document_no", c.lower())), None)
        return str(row.get(field) or "") if field else ""

    def account_text(row: dict[str, Any], side: str) -> str:
        pats = (r"bank.*account", r"ledger", r"account.*number", r"account_no", r"account code")
        field = next((c for c in row if any(re.search(p, c.lower()) for p in pats)), None)
        return str(row.get(field) or "") if field else ""

    def narr_text(row: dict[str, Any], side: str) -> str:
        field = fields[side].get("narration")
        if side == "left" and field and re.search(r"reference|utr|payment_ref", field.lower()):
            party = party_text(row, side)
            if party: return party
        return str(row.get(field) or "") if field else ""

    # Match the engine population: control rows and blank footers belong in the
    # preserved source extract, but not in transaction coverage statistics.
    def source_order(row: dict[str, Any], side: str):
        raw_id = _row_id(row)
        try:
            row_number = int(raw_id)
        except (TypeError, ValueError):
            row_number = 0
        return (date_text(row, side), row_number)

    source_rows = {side: sorted(
        (row for row in raw_source_rows[side] if date_text(row, side) and signed(row, side) is not None),
        key=lambda row: source_order(row, side),
    ) for side in sides}
    display_ids = {side: {_row_id(row, i): f"{'BB' if side == 'left' else 'BS'}{i}"
                          for i, row in enumerate(source_rows[side], 1)} for side in sides}

    # Build a mutually exclusive source-row allocation index for both sides.
    allocation: dict[str, dict[str, dict[str, Any]]] = {"left": {}, "right": {}}
    matched_records: list[dict[str, Any]] = []
    pass_labels = (("pass1_reference_matches", "Reference, date and amount"),
                   ("pass2_date_amount_matches", "Date and amount"),
                   ("pass3_amount_only_matches", "Amount only; date differs"))
    for result_key, base_label in pass_labels:
        for match in result.get(result_key, []):
            label = base_label
            category = match.get("category", "")
            if category == "Amount Mismatch": label = "Amount mismatch"
            elif category == "Date Mismatch": label = "Date mismatch"
            elif category == "Reference Mismatch": label = "Reference mismatch"
            elif category == "Amount Matched — date differs": label = "Amount only; date differs"
            elif category == "Date & Amount Matched": label = "Date and amount"
            elif category == "Reference Matched": label = "Reference, date and amount"
            if match.get("stage_label"):
                label = match["stage_label"]  # a stage added after the engine (for example the cheque number)
            matched_records.append({"match": match, "label": label, "left": [match.get("left")], "right": [match.get("right")]})
    for index, group in enumerate(result.get("grouped_matches", []), start=1):
        matched_records.append({"match": group, "label": group.get("stage_label") or "Grouped exact total", "left": group.get("left_records", []), "right": group.get("right_records", []), "group": index})

    for record in matched_records:
        match = record["match"]
        pair_info = {"label": record["label"], "match": match, "group": record.get("group")}
        for side in sides:
            for row in record[side]:
                if isinstance(row, dict):
                    allocation[side].setdefault(_row_id(row), pair_info)

    query_by_source: dict[str, list[str]] = {"left": {}, "right": {}}
    query_criteria_by_source: dict[str, dict[str, set[str]]] = {"left": {}, "right": {}}
    query_rows: list[list[Any]] = []
    for query in result.get("verification_candidates", []):
        left = query.get("left") if isinstance(query.get("left"), dict) else {}
        right = query.get("right") if isinstance(query.get("right"), dict) else {}
        query_label = query.get("status", "REVIEW_REQUIRED")
        left_source_id, right_source_id = _row_id(left), _row_id(right)
        if left_source_id: query_by_source["left"].setdefault(left_source_id, []).append(query_label)
        if right_source_id: query_by_source["right"].setdefault(right_source_id, []).append(query_label)
        criteria = {str(value).lower() for value in (query.get("criteria") or [])}
        if left_source_id: query_criteria_by_source["left"].setdefault(left_source_id, set()).update(criteria)
        if right_source_id: query_criteria_by_source["right"].setdefault(right_source_id, set()).update(criteria)
        left_id = display_ids["left"].get(left_source_id, left_source_id)
        right_id = display_ids["right"].get(right_source_id, right_source_id)
        query_rows.append([query_label, query.get("confidence"), ", ".join(query.get("criteria", [])),
            "; ".join(query.get("matching_combinations", [])), left_id, query.get("left_date"), query.get("left_amount"),
            query.get("left_narration", ""), right_id, query.get("right_date"), query.get("right_amount"),
            query.get("right_narration", ""), query.get("amount_variance"), "Confirm against original evidence before sign-off"])

    for side, row_list in (("left", result.get("unmatched_left", [])), ("right", result.get("unmatched_right", []))):
        for row in row_list:
            if not isinstance(row, dict): continue
            rid = _row_id(row)
            line_id = display_ids[side].get(rid, rid)
            query_by_source[side].setdefault(rid, []).append("NOT_FOUND_ON_OTHER_SIDE")
            left_row, right_row = (row, {}) if side == "left" else ({}, row)
            query_rows.append(["NOT_FOUND_ON_OTHER_SIDE", "", "unmatched source line", "No allocation found",
                line_id if side == "left" else "", date_text(left_row, "left") if left_row else "", signed(left_row, "left") if left_row else "",
                narr_text(left_row, "left") if left_row else "", line_id if side == "right" else "", date_text(right_row, "right") if right_row else "",
                signed(right_row, "right") if right_row else "", narr_text(right_row, "right") if right_row else "", "",
                "Investigate timing, missing posting, or source completeness"])

    def query_flags(side: str, row: dict[str, Any]) -> list[str]:
        source_id = _row_id(row)
        record = allocation[side].get(source_id)
        criteria = query_criteria_by_source[side].get(source_id, set())
        flags: dict[int, str] = {}
        if record is None:
            flags[7] = "No entry found on the other source; investigate completeness or timing."
        elif record.get("group"):
            flags[2] = "Grouped total; verify every constituent line before allocation."
            method = str((record.get("match") or {}).get("method") or "").lower()
            if any(term in method for term in ("reversal", "return", "cancel")):
                flags[1] = "Potential reversal or cancellation; verify both legs and the net effect."
            if "cheque" in method:
                flags[8] = "Cheque batch agreed by total only; obtain deposit-slip or bank-batch support."
            if any(term in method for term in ("journal", "inter-account", "transfer")):
                flags[9] = "Possible inter-account journal; confirm both bank ledgers and transfer evidence."
        match = (record or {}).get("match") or {}
        category = str(match.get("category") or "").lower()
        if "reference" in criteria or "narration_reference_fuzzy" in criteria or "reference mismatch" in category:
            flags[3] = "Reference is missing, differs, or is supported by a narration key; confirm source documents."
        if "date" in criteria or "date mismatch" in category or "date differs" in category:
            flags[4] = "Date differs or is part of a date-window candidate; confirm posting and value dates."
        if "narration" in criteria:
            flags[5] = "Party or narration similarity is only a review clue; confirm the counterparty."
        if "amount" in criteria or "amount mismatch" in category:
            flags[6] = "Amount differs or is an amount-only candidate; confirm gross/net and fees."
        return [flags.get(i, "") for i in range(1, 10)]

    out_path = Path(output_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    client_name = str(result.get("client_name") or "").strip()
    report_title = f"{client_name} — Bank and Book Reconciliation" if client_name else title
    slug = re.sub(r"[^A-Za-z0-9]+", "_", report_title).strip("_")[:54] or "bank_book_reconciliation"
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    file_path = out_path / f"{slug}_{stamp}.xlsx"

    wb = Workbook()
    wb.remove(wb.active)
    navy, teal, copper = "1F3864", "0F6B78", "B85E3B"
    line = Side(style="thin", color="D8DEE8")
    border = Border(left=line, right=line, top=line, bottom=line)
    money_fmt = '#,##0.00;[Red](#,##0.00)'
    date_fmt = "dd-mmm-yyyy"
    header_fill = PatternFill("solid", fgColor=navy)

    def add_sheet(name: str, title_text: str, subtitle: str = ""):
        ws = wb.create_sheet(name)
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws["A1"] = title_text
        ws["A1"].font = Font(name="Calibri", size=15, bold=True, color=navy)
        if subtitle:
            ws["A2"] = subtitle
            ws["A2"].font = Font(name="Calibri", size=10, color="596579", italic=True)
            ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
        return ws

    def style_of(ws: Any, font: Any = None, alignment: Any = None, fill: Any = None, with_border: bool = False) -> Any:
        """A style built once, to be stamped onto many cells. Building a Font and Alignment for every cell made large
        workpapers take minutes (openpyxl hashes every style object it is given); the resulting look is identical."""
        from openpyxl.cell.cell import Cell
        prototype = Cell(ws)
        if font is not None:
            prototype.font = font
        if alignment is not None:
            prototype.alignment = alignment
        if with_border:
            prototype.border = border
        if fill is not None:
            prototype.fill = fill
        return (prototype._style, font is not None, alignment is not None, with_border, fill is not None)

    formula_fonts: dict[int, Any] = {}

    def formula_font_style(ws: Any) -> Any:
        key = id(ws)
        if key not in formula_fonts:
            formula_fonts[key] = style_of(ws, Font(color="596579", size=9))
        return formula_fonts[key]

    def stamp(cell: Any, style: Any) -> None:
        """Set only the style parts the prototype defines, so number formats and anything set earlier are kept."""
        from copy import copy
        from openpyxl.styles.cell_style import StyleArray
        proto, has_font, has_align, has_border, has_fill = style
        current = copy(cell._style) if cell._style is not None else StyleArray()
        if has_font:
            current.fontId = proto.fontId
        if has_align:
            current.alignmentId = proto.alignmentId
        if has_border:
            current.borderId = proto.borderId
        if has_fill:
            current.fillId = proto.fillId
        cell._style = current

    def table(ws, headers: list[str], rows: list[list[Any]], start_row: int = 4, name: str | None = None):
        header_style = style_of(ws, Font(name="Calibri", size=10, bold=True, color="FFFFFF"),
                                Alignment(horizontal="center", vertical="center", wrap_text=True), header_fill, True)
        plain_style = style_of(ws, Font(name="Calibri", size=10, color="202938"), Alignment(vertical="top", wrap_text=True), None, True)
        striped_style = style_of(ws, Font(name="Calibri", size=10, color="202938"), Alignment(vertical="top", wrap_text=True),
                                 PatternFill("solid", fgColor="F6F8FB"), True)
        for col, label in enumerate(headers, 1):
            stamp(ws.cell(start_row, col, label), header_style)
        ws.row_dimensions[start_row].height = 34
        rows = [list(values[:len(headers)]) + [""] * max(0, len(headers) - len(values)) for values in rows]
        for i, values in enumerate(rows, start_row + 1):
            style = striped_style if i % 2 else plain_style
            for j, value in enumerate(values, 1):
                stamp(ws.cell(i, j, value), style)
        if rows:
            ws.auto_filter.ref = f"A{start_row}:{get_column_letter(len(headers))}{start_row + len(rows)}"
            if name:
                safe = re.sub(r"[^A-Za-z0-9_]", "", name)[:240]
                tab = Table(displayName=safe or "DataTable", ref=ws.auto_filter.ref)
                tab.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True,
                                                    showColumnStripes=False, showFirstColumn=False, showLastColumn=False)
                ws.add_table(tab)
        ws.freeze_panes = f"A{start_row + 1}"
        for col, header in enumerate(headers, 1):
            values = [len(str(header))] + [min(56, len(str(row[col-1] or ""))) for row in rows[:1500]]
            ws.column_dimensions[get_column_letter(col)].width = min(max(max(values, default=14) + 3, 12), 48)
        return start_row + len(rows)

    # Front page: workpaper purpose, period and control totals.
    readme = add_sheet("Read Me", report_title, "Bank statement against the bank book · prepared by GenesisAI local deterministic reconciliation")
    readme["A4"] = "What this workpaper shows"; readme["A4"].font = Font(bold=True, color=teal, size=12)
    readme["A5"] = "Every parsed bank line and book entry is listed in both directions. Exact reference, date-and-amount, amount-only and grouped allocations are labelled separately. Review queries remain visible and should be resolved against source evidence before sign-off."
    readme["A5"].alignment = Alignment(wrap_text=True, vertical="top")
    readme.merge_cells("A5:H6")
    all_dates = [date_text(row, side) for side in sides for row in source_rows[side] if date_text(row, side)]
    readme["A8"] = "Period"; readme["B8"] = f"{min(all_dates)} to {max(all_dates)}" if all_dates else "Not available"
    readme["A9"] = "Client / entity"; readme["B9"] = client_name or "Not provided"
    readme["A10"] = "Book source"; readme["B10"] = (metadata.get("left") or {}).get("file", "")
    readme["A11"] = "Book sheet / header row"; readme["B11"] = f"{(metadata.get('left') or {}).get('sheet_name','')} / {(metadata.get('left') or {}).get('header_row','')}"
    readme["A12"] = "Bank statement source"; readme["B12"] = (metadata.get("right") or {}).get("file", "")
    readme["A13"] = "Bank sheet / header row"; readme["B13"] = f"{(metadata.get('right') or {}).get('sheet_name','')} / {(metadata.get('right') or {}).get('header_row','')}"
    readme["A14"] = "Vendor master"; readme["B14"] = (metadata.get("vendor_master") or {}).get("file", "Not provided")
    readme["A15"] = "Purchase register"; readme["B15"] = (metadata.get("purchase_register") or {}).get("file", "Not provided")
    for cell in ("A8", "A9", "A10", "A11", "A12", "A13", "A14", "A15"):
        readme[cell].font = Font(bold=True, color=navy)
    readme["A17"] = "How to review this workpaper"
    readme["A17"].font = Font(bold=True, color=teal, size=12)
    readme_map = [
        ["Summary", "Status, result, source-line counts, gross values and control totals."],
        ["Report", "Match-method totals with links to each directional source register."],
        ["Report BS vs BB vs PR", "Coverage of the bank statement, bank book, vendor master and purchase register."],
        ["Bank vs Books", "Every statement line, its book counterpart and the match basis."],
        ["Books vs Bank", "Every bank-book entry, its statement counterpart and the match basis."],
        ["Matching stages", "Lines matched by the additional stages (cheque number, narration amounts, one-to-many, part payments, deposit batches), each with its review status and reason."],
        ["Reconciling items", "Every open line described (bank charge, interest, outstanding, in transit) and the proof that the difference is fully explained."],
        ["Things to check", "Open lines and review reasons, itemised by source row."],
        ["Queries", "Candidate pairs and unmatched items. Candidates are not confirmed matches."],
        ["Groups", "Bulk totals with each constituent row shown for allocation review."],
        ["Compared as totals", "Directional movement, opening and closing balances."],
        ["Reversals", "Potential cancellation and reversal pairs requiring source review."],
        ["Cheque deposits", "Cheque batch entries identified by the available source fields."],
        ["Q1", "Reversal or cancellation query schedule."],
        ["Q2", "Grouped entry query schedule."],
        ["Q3", "Reference missing or different query schedule."],
        ["Q4", "Date difference query schedule."],
        ["Q5", "Party name and narration query schedule."],
        ["Q6", "Amount difference query schedule."],
        ["Q7", "Unmatched source lines."],
        ["Q8", "Cheque batch query schedule."],
        ["Q9", "Inter-account journal query schedule."],
        ["Mapped lines", "One-to-one and grouped line allocations with match basis."],
        ["Party bank vs books vs master", "Vendor identity and account checks across available sources."],
        ["Purchase register vs bank", "Bank payments against purchase totals net of TDS."],
        ["Vendor Queries", "Separate vendor-master and purchase-register follow-up questions."],
        ["Vendor master source", "Mapped vendor-master rows retained for traceability."],
        ["Purchase register source", "Purchase rows retained with period inclusion and net-of-TDS values."],
        ["Checks we ran", "Control checks returned by the deterministic engine."],
        ["Files used", "Source file names, selected sheets and header rows."],
        ["Bank statement (combined)", "Parsed bank statement transaction rows used by the procedure."],
        ["Bank book (combined)", "Parsed bank book transaction rows used by the procedure."],
    ]
    table(readme, ["Sheet", "Purpose"], readme_map, 18, "ReadMeSheetIndex")
    for row_idx in range(19, 19 + len(readme_map)):
        cell = readme.cell(row_idx, 1)
        cell.hyperlink = f"#'{cell.value}'!A1"
        cell.style = "Hyperlink"
    readme.column_dimensions["A"].width = 30; readme.column_dimensions["B"].width = 74
    for col in "CDEFGH": readme.column_dimensions[col].width = 16

    # Main two-way line registers.
    match_for_left: dict[str, str] = {}
    match_for_right: dict[str, str] = {}
    match_detail_left: dict[str, dict[str, Any]] = {}
    match_detail_right: dict[str, dict[str, Any]] = {}
    for record in matched_records:
        match = record["match"]
        left_ids = [display_ids["left"].get(_row_id(r), _row_id(r)) for r in record["left"] if isinstance(r, dict)]
        right_ids = [display_ids["right"].get(_row_id(r), _row_id(r)) for r in record["right"] if isinstance(r, dict)]
        references = f"Book rows {', '.join(left_ids) or '—'} ↔ Bank rows {', '.join(right_ids) or '—'}"
        # Registers use source_row IDs as lookup keys. Keep display IDs only in
        # the visible text above; mixing the two caused the counterpart column
        # to be blank for every one-to-one match.
        for row in record["left"]:
            source_id = _row_id(row)
            match_for_left[source_id] = references
            match_detail_left[source_id] = record
        for row in record["right"]:
            source_id = _row_id(row)
            match_for_right[source_id] = references
            match_detail_right[source_id] = record

    def line_status(side: str, row: dict[str, Any]) -> str:
        record = allocation[side].get(_row_id(row))
        if not record:
            return "Needs checking"
        if record.get("group"):
            method = str((record.get("match") or {}).get("method", "")).lower()
            if any(term in method for term in ("reversal", "return", "cancel")):
                return "Reversed or cancelled"
            return "Matched as a set"
        match = record.get("match") or {}
        if match.get("confirmation_required") or match.get("category") in {
            "Amount Mismatch", "Date Mismatch", "Reference Mismatch", "Amount Matched — date differs",
        }:
            return "Needs checking"
        return "Matched"

    def counterpart_values(side: str, row: dict[str, Any]) -> list[Any]:
        other_side = "left" if side == "right" else "right"
        detail_map = match_detail_right if side == "right" else match_detail_left
        detail = detail_map.get(_row_id(row))
        if not detail:
            return ["", "", "", "", "", None, None, "No", "", "Not allocated", "",
                    "No corresponding source line was allocated; investigate in Queries."]
        linked = [x for x in detail.get(other_side, []) if isinstance(x, dict)]
        match = detail.get("match") or {}
        is_group = bool(detail.get("group"))
        ids = [display_ids[other_side].get(_row_id(x), _row_id(x)) for x in linked]
        first = linked[0] if linked else {}
        outgoing = sum(abs(signed(x, other_side) or 0.0) for x in linked if (signed(x, other_side) or 0.0) < 0)
        incoming = sum((signed(x, other_side) or 0.0) for x in linked if (signed(x, other_side) or 0.0) > 0)
        amount_agrees = abs(float(match.get("variance") or 0.0)) <= float(parameters.get("amount_tolerance", 0.01))
        date_gap = None
        if len(linked) == 1:
            first_date, other_date = date_text(row, side), date_text(first, other_side)
            if first_date and other_date:
                try:
                    date_gap = abs((datetime.strptime(first_date, "%Y-%m-%d") - datetime.strptime(other_date, "%Y-%m-%d")).days)
                except ValueError:
                    pass
        key_basis = "Reference / narration key" if match.get("reference") else str(
            match.get("category") or detail.get("label") or "Engine allocation")
        explanation = ""
        if is_group:
            explanation = "Grouped totals do not prove line-by-line allocation; check every constituent row."
        elif match.get("confirmation_required"):
            explanation = str(match.get("review_reason") or "Corroboration is incomplete; confirm against source evidence.")
        elif match.get("category") in {"Amount Mismatch", "Date Mismatch", "Reference Mismatch"}:
            explanation = f"Reference-key pair has a {str(match.get('category')).lower()}; investigate before sign-off."
        elif not amount_agrees:
            explanation = "Counterpart amount variance requires review."
        return [", ".join(ids), ", ".join(date_text(x, other_side) for x in linked),
                ", ".join((ref_text(x, other_side) or voucher_text(x, other_side)) for x in linked),
                " / ".join(dict.fromkeys(party_text(x, other_side) for x in linked if party_text(x, other_side))),
                " / ".join(dict.fromkeys(narr_text(x, other_side) for x in linked if narr_text(x, other_side)))[:2000],
                round(outgoing, 2) if outgoing else None, round(incoming, 2) if incoming else None,
                "Yes" if amount_agrees else "No", date_gap, key_basis,
                str(match.get("method") or match.get("match_type") or detail.get("label") or "Grouped allocation") if is_group else detail.get("label", ""),
                explanation]

    def source_balance(row: dict[str, Any], side: str) -> Any:
        if side != "right":
            return None
        field = next((c for c in row if re.search(r"(^|[_ ])(running[_ ]?)?(account[_ ]?)?(balance|closing[_ ]balance)([_ ]|$)", c.lower())), None)
        return parse_currency_or_number(row.get(field)) if field else None

    def source_party_code(row: dict[str, Any], side: str) -> str:
        field = next((c for c in row if re.search(r"vendor.*code|supplier.*code|party.*code|creditor.*code", c.lower())), None)
        return str(row.get(field) or "") if side == "left" and field else ""

    def normalized_ref(value: Any) -> str:
        return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())

    def register_rows(side: str) -> list[list[Any]]:
        rows = []
        for n, row in enumerate(source_rows[side], 1):
            source_id = _row_id(row, n)
            rid = display_ids[side].get(source_id, source_id)
            record = allocation[side].get(source_id)
            label = record["label"] if record else "Not found"
            match = record["match"] if record else {}
            if record and record.get("group"):
                label = f"{record['label']} · review allocation"
            related = match_for_left.get(source_id, "") if side == "left" else match_for_right.get(source_id, "")
            amt = signed(row, side)
            counterpart = counterpart_values(side, row)
            other_side = "left" if side == "right" else "right"
            detail_map = match_detail_right if side == "right" else match_detail_left
            detail = detail_map.get(source_id)
            linked = [x for x in (detail or {}).get(other_side, []) if isinstance(x, dict)]
            own_date = date_text(row, side)
            other_dates = [date_text(x, other_side) for x in linked if date_text(x, other_side)]
            date_gaps: list[int] = []
            for other_date in other_dates:
                try:
                    date_gaps.append(abs((datetime.strptime(own_date, "%Y-%m-%d") - datetime.strptime(other_date, "%Y-%m-%d")).days))
                except ValueError:
                    pass
            gap = min(date_gaps) if date_gaps else None
            match = (detail or {}).get("match") or {}
            tolerance = float(parameters.get("amount_tolerance", 0.01))
            own_ref = ref_text(row, side)
            reference_field = fields[side].get("ref")
            source_reference = str(row.get(reference_field) or "") if reference_field else ""
            if not linked:
                reference_check = date_check = amount_check = party_check = "Not compared — no counterpart"
            else:
                other_refs = [ref_text(x, other_side) or voucher_text(x, other_side) for x in linked]
                own_norm = normalized_ref(own_ref)
                other_norms = [normalized_ref(x) for x in other_refs if normalized_ref(x)]
                reference_check = ("Same after normalisation" if own_norm and own_norm in other_norms else
                                   "Different — review" if own_norm and other_norms else "Not compared — reference missing")
                date_check = ("Same date" if gap == 0 else
                              f"Within {int(parameters.get('date_window_days', 5))} days" if gap is not None and gap <= int(parameters.get('date_window_days', 5)) else
                              f"Different by {gap} days" if gap is not None else "Not compared — date missing")
                amount_check = ("Grouped total only" if detail and detail.get("group") else
                                "Agrees" if abs(float(match.get("variance") or 0.0)) <= tolerance else "Differs — review")
                own_party = normalized_ref(party_text(row, side))
                other_party_values = [normalized_ref(party_text(x, other_side)) for x in linked]
                party_check = ("Agrees" if own_party and own_party in other_party_values else
                               "Differs — review" if own_party and any(other_party_values) else "Not compared — party missing")
            other_ref_values = [ref_text(x, other_side) or voucher_text(x, other_side) for x in linked]
            bank_ref_read = own_ref if side == "right" else "; ".join(x for x in other_ref_values if x)
            book_ref_read = own_ref if side == "left" else "; ".join(x for x in other_ref_values if x)
            method = str(label or match.get("category") or "Not found")
            query_columns = query_flags(side, row)
            source_file = str(row.get("source_file") or row.get("__source_file__") or "")
            source_row = str(row.get("source_row", row.get("__source_row__", n)))
            reason = counterpart[11] if len(counterpart) > 11 else ""
            counterpart_label = "bank line" if side == "left" else "book entry"
            counterpart_ids = ", ".join(display_ids[other_side].get(_row_id(x), _row_id(x)) for x in linked)
            counterpart_text = f"{counterpart_label}{'s' if len(linked) != 1 else ''} {counterpart_ids}" if linked else "the other source"
            category = str(match.get("category") or "")
            if not linked:
                plain_words = "No counterpart was allocated. Check for a missing posting, timing difference, or an incomplete source."
            elif record and record.get("group") and (record.get("match") or {}).get("review_reason"):
                plain_words = (f"{record['label']}: {match['review_reason']} Linked to {counterpart_text}. Review status: {match.get('review_status', 'REVIEW_REQUIRED')}.")
            elif record and record.get("group"):
                plain_words = f"The grouped total points to {counterpart_text}; it does not prove each individual allocation. Review every line in Groups."
            elif category == "Reference Matched":
                plain_words = f"Matched to {counterpart_text} on the reference, date, and signed amount."
            elif category == "Date Mismatch":
                plain_words = f"The reference key matched to {counterpart_text}, but the posting dates are {gap if gap is not None else 'different'} day(s) apart. Confirm the posting and value dates."
            elif category == "Amount Mismatch":
                plain_words = f"The reference key matched to {counterpart_text}, but the signed amounts differ by {abs(float(match.get('variance') or 0.0)):,.2f}. Investigate before sign-off."
            elif category == "Reference Mismatch":
                plain_words = f"Date and signed amount point to {counterpart_text}, but the reference fields differ. Confirm the source documents."
            elif category == "Date & Amount Matched" and match.get("confirmation_required"):
                plain_words = f"Date and signed amount point to {counterpart_text}; independent reference or party support is incomplete. Review before clearing."
            elif category == "Date & Amount Matched":
                plain_words = f"Matched to {counterpart_text} by date and signed amount."
            elif category == "Amount Matched — date differs":
                plain_words = f"The amount points to {counterpart_text}, but the date differs. This candidate needs review before it is cleared."
            else:
                plain_words = f"Allocated to {counterpart_text} by {method.lower()}; confirm against the original evidence."
            if reason:
                plain_words = reason
            if side == "right":
                data = [rid, line_status(side, row), plain_words, account_text(row, side), own_date,
                        narr_text(row, side), source_reference, party_text(row, side),
                        abs(amt) if amt is not None and amt < 0 else None,
                        amt if amt is not None and amt > 0 else None, source_balance(row, side), source_file, source_row,
                        counterpart[0], counterpart[1], ", ".join(voucher_text(x, other_side) for x in linked if voucher_text(x, other_side)),
                        counterpart[2], counterpart[3], round(sum(signed(x, other_side) or 0.0 for x in linked), 2) if linked else None,
                        reference_check, "Reference field" if fields[side].get("ref") else "Narration / transaction ID",
                        date_check, gap, amount_check, match.get("variance"), party_check, *query_columns,
                        method, bank_ref_read, book_ref_read, None, None, None]
            else:
                data = [rid, line_status(side, row), plain_words, account_text(row, side), own_date,
                        voucher_text(row, side), source_reference, party_text(row, side), source_party_code(row, side),
                        amt, source_file, source_row,
                        counterpart[0], counterpart[1], counterpart[4], ", ".join(other_ref_values), counterpart[3],
                        round(sum(signed(x, other_side) or 0.0 for x in linked), 2) if linked else None,
                        reference_check, "Reference field" if fields[other_side].get("ref") else "Narration / transaction ID",
                        date_check, gap, amount_check, match.get("variance"), party_check, *query_columns,
                        method, bank_ref_read, book_ref_read, None, None, None]
            rows.append(data)
        return rows

    bank_rows = register_rows("right")
    book_rows = register_rows("left")
    query_headers = [f"Q{i} · {label}" for i, label in enumerate(("Reversal or cancellation", "Group entry", "Reference check", "Date check", "Party name", "Amount check", "Not found", "Cheque batch", "Inter-account journal"), 1)]
    tail_headers = ["How it was matched", "Bank reference as read", "Book reference as read",
                    "Bank reference given (formula)", "Book reference given (formula)", "Same reference on both sides (formula)"]
    bank_headers = ["Serial", "What we found", "In plain words", "Bank", "Date", "Details on the statement", "Reference", "Party name per the statement", "Money out", "Money in", "Balance", "Statement file", "Row in file", "Book entry no.", "Date", "Voucher", "Reference", "Party name", "Amount", "Reference check", "Bank reference read from", "Date check", "Days apart", "Amount check", "Amount difference", "Party name check", *query_headers, *tail_headers]
    book_headers = ["Serial", "What we found", "In plain words", "Ledger", "Date", "Voucher", "Reference", "Party name", "Code", "Amount", "Book file", "Row in file", "Bank line no.", "Date", "Details on the statement", "Reference", "Party name per the statement", "Amount", "Reference check", "Bank reference read from", "Date check", "Days apart", "Amount check", "Amount difference", "Party name check", *query_headers, *tail_headers]
    ws_bank = add_sheet("Bank vs Books", "Bank vs Books · every statement line", "Each bank line appears once. Grouped allocations retain all source-row references.")
    table(ws_bank, bank_headers, bank_rows, 2)
    ws_book = add_sheet("Books vs Bank", "Books vs Bank · every book entry", "Reverse-direction view; each book entry appears once and points back to its bank line or review query.")
    table(ws_book, book_headers, book_rows, 2)
    for ws, rows, source_side in ((ws_bank, bank_rows, "right"), (ws_book, book_rows, "left")):
        ws.freeze_panes = "D3"
        ws.row_dimensions[1].height = 22
        ws.row_dimensions[2].height = 48
        if source_side == "right":
            groups = [(1, 3, "WHAT WE FOUND", "DCE5F3"),
                      (4, 13, "AS PER THE BANK STATEMENT", "E2F0F1"),
                      (14, 19, "AS PER THE BANK BOOK", "E2F0F1"),
                      (20, 26, "THE CHECKS", "F0F2F6"),
                      (27, 35, "QUERIES · Q1 TO Q9", "F8EAE5"),
                      (36, 36, "", "DCE5F3"),
                      (37, 41, "REFERENCE CROSS-CHECK", "F0F2F6")]
            bank_ref_col, book_ref_col = 37, 38
            formula_cols = (39, 40, 41)
            query_range = range(27, 36)
        else:
            groups = [(1, 3, "WHAT WE FOUND", "DCE5F3"),
                      (4, 12, "AS PER THE BANK BOOK", "E2F0F1"),
                      (13, 18, "AS PER THE BANK STATEMENT", "E2F0F1"),
                      (19, 25, "THE CHECKS", "F0F2F6"),
                      (26, 34, "QUERIES · Q1 TO Q9", "F8EAE5"),
                      (35, 35, "", "DCE5F3"),
                      (36, 40, "REFERENCE CROSS-CHECK", "F0F2F6")]
            bank_ref_col, book_ref_col = 36, 37
            formula_cols = (38, 39, 40)
            query_range = range(26, 35)
        for start_col, end_col, label, color in groups:
            if start_col < end_col:
                ws.merge_cells(start_row=1, start_column=start_col, end_row=1, end_column=end_col)
            cell = ws.cell(1, start_col, label)
            cell.fill = PatternFill("solid", fgColor=color)
            cell.font = Font(bold=True, color=navy, size=9)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for col_idx in range(start_col, end_col + 1):
                ws.cell(1, col_idx).fill = PatternFill("solid", fgColor=color)
        for row_idx in range(3, 3 + len(rows)):
            formula_row = row_idx
            bank_ref_letter = get_column_letter(bank_ref_col)
            book_ref_letter = get_column_letter(book_ref_col)
            bank_given_letter = get_column_letter(formula_cols[0])
            book_given_letter = get_column_letter(formula_cols[1])
            bank_norm = f'UPPER(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE({bank_ref_letter}{formula_row}," ",""),"-",""),"/",""))'
            book_norm = f'UPPER(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE({book_ref_letter}{formula_row}," ",""),"-",""),"/",""))'
            bank_narr_col = "F" if source_side == "right" else "O"
            bank_narr = f'UPPER(SUBSTITUTE({bank_narr_col}{formula_row}," ",""))'
            ws.cell(row_idx, formula_cols[0], f'=IF(LEN(TRIM({bank_ref_letter}{formula_row}))>0,"Yes","No")')
            ws.cell(row_idx, formula_cols[1], f'=IF(LEN(TRIM({book_ref_letter}{formula_row}))>0,"Yes","No")')
            ws.cell(row_idx, formula_cols[2],
                    f'=IF(OR({bank_given_letter}{formula_row}="No",{book_given_letter}{formula_row}="No"),"",'
                    f'IF(OR({bank_norm}={book_norm},'
                    f'AND(LEN({book_norm})>=8,ISNUMBER(SEARCH({book_norm},{bank_narr}))),'
                    f'AND(LEN({bank_norm})>=8,ISNUMBER(SEARCH({bank_norm},{book_norm}))),'
                    f'AND(LEN({book_norm})>=8,ISNUMBER(SEARCH({book_norm},{bank_norm})))) ,"Yes","No"))')
            for col_idx in formula_cols:
                stamp(ws.cell(row_idx, col_idx), formula_font_style(ws))
            if source_side == "right":
                for col_idx in (9, 10, 11, 19, 25): ws.cell(row_idx, col_idx).number_format = money_fmt
                for col_idx in (5, 15): ws.cell(row_idx, col_idx).number_format = date_fmt
                ws.cell(row_idx, 23).number_format = "0"
            else:
                for col_idx in (10, 18, 24): ws.cell(row_idx, col_idx).number_format = money_fmt
                for col_idx in (5, 14): ws.cell(row_idx, col_idx).number_format = date_fmt
                ws.cell(row_idx, 22).number_format = "0"
        active_headers = bank_headers if source_side == "right" else book_headers
        ws.auto_filter.ref = f"A2:{get_column_letter(len(active_headers))}{max(2, 2 + len(rows))}"
        register_header = style_of(ws, Font(name="Cambria", size=9, bold=True, color="FFFFFF"),
                                   Alignment(horizontal="center", vertical="center", wrap_text=True), PatternFill("solid", fgColor=navy))
        register_body = style_of(ws, Font(name="Cambria", size=9, color="202938"), Alignment(vertical="center", wrap_text=False))
        for col_idx in range(1, len(active_headers) + 1):
            stamp(ws.cell(2, col_idx), register_header)
        fills_by_color: dict[str, Any] = {}
        status_fills = {"Matched": "DCE6D5", "Matched as a set": "DDE6EF",
                        "Reversed or cancelled": "F3E3D3", "Needs checking": "F6D8D0"}
        for row_idx in range(3, 3 + len(rows)):
            ws.row_dimensions[row_idx].height = 16
            for col_idx in range(1, len(active_headers) + 1):
                stamp(ws.cell(row_idx, col_idx), register_body)
            fill_color = status_fills.get(str(ws.cell(row_idx, 2).value or ""))
            if fill_color:
                stamp(ws.cell(row_idx, 2), fills_by_color.setdefault(fill_color, style_of(ws, fill=PatternFill("solid", fgColor=fill_color))))
        for row_idx in range(3, 3 + len(rows)):
            for col_idx in query_range:
                if ws.cell(row_idx, col_idx).value:
                    stamp(ws.cell(row_idx, col_idx), fills_by_color.setdefault("FFF1EC", style_of(ws, fill=PatternFill("solid", fgColor="FFF1EC"))))
        widths = ([8, 22, 66, 7, 11, 40, 18, 26, 13, 13, 14, 20, 9, 13, 11, 20, 18, 26, 14,
                   26, 16, 20, 8, 16, 14, 30, 30, 14, 32, 32, 34, 28, 34, 30, 46, 46, 20, 20, 12, 12, 13]
                  if source_side == "right" else
                  [8, 22, 66, 13, 11, 20, 18, 28, 16, 14, 30, 9, 13, 11, 40, 18, 26, 14, 26,
                   16, 20, 8, 16, 14, 30, 30, 14, 32, 32, 34, 28, 34, 30, 46, 46, 20, 20, 12, 12, 13])
        for col, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(col)].width = width

    # Consolidated source register, following the supplied workbook's Main Sheet
    # approach while retaining both sources, row references, matching basis and
    # query links in one filterable schedule.
    main = add_sheet("Main Sheet", "Bank and book working · consolidated source lines",
                     "One row per transaction line from either source. Debit and credit are shown in bank-account direction.")
    main_rows = []
    for side, label in (("right", "Bank statement"), ("left", "Bank book")):
        for n, row in enumerate(source_rows[side], 1):
            source_id = _row_id(row, n)
            record = allocation[side].get(source_id)
            method = record.get("label", "Not found") if record else "Not found"
            if record and record.get("group"):
                method = f"{record['label']} · review allocation"
            related = match_for_right.get(source_id, "") if side == "right" else match_for_left.get(source_id, "")
            amount = signed(row, side)
            main_rows.append([label, str(row.get("source_file") or row.get("__source_file__") or ""),
                str(row.get("source_row", row.get("__source_row__", n))), date_text(row, side), ref_text(row, side),
                party_text(row, side), narr_text(row, side), abs(amount) if amount is not None and amount < 0 else None,
                amount if amount is not None and amount > 0 else None, amount, method, related,
                "; ".join(query_by_source[side].get(source_id, []))])
    table(main, ["Source", "File", "Source row", "Date", "Reference", "Party", "Description / narration",
                 "Debit / payment", "Credit / receipt", "Signed amount", "Matching method", "Counterpart lines", "Query refs"],
          main_rows, 4, "MainReconciliationLines")
    for row_idx in range(5, 5 + len(main_rows)):
        main.cell(row_idx, 4).number_format = date_fmt
        for col_idx in (8, 9, 10): main.cell(row_idx, col_idx).number_format = money_fmt

    # A distinct bulk schedule keeps exact aggregate groups reviewable instead
    # of making a one-to-many allocation look like a row-level match.
    bulk_sheet = add_sheet("Bulk Entries", "Bulk and grouped entries",
                           "Each set is compared by total only; check constituent evidence before allocating it to individual entries.")
    bulk_rows = []
    for number, group in enumerate(result.get("grouped_matches", []), 1):
        lefts, rights = group.get("left_records", []), group.get("right_records", [])
        bulk_rows.append([number, group.get("date", ""), group.get("method", group.get("category", "")),
            ", ".join(display_ids["left"].get(_row_id(r), _row_id(r)) for r in lefts), len(lefts), group.get("left_total"),
            ", ".join(display_ids["right"].get(_row_id(r), _row_id(r)) for r in rights), len(rights), group.get("right_total"),
            group.get("variance"), "Review the evidence for each constituent line; totals do not prove individual allocation"])
    if not bulk_rows:
        bulk_rows = [["No grouped allocations identified by the current engine rules"] + [""] * 10]
    table(bulk_sheet, ["Group", "Date", "Method", "Book rows", "Book lines", "Book total", "Bank rows", "Bank lines", "Bank total", "Variance", "Review note"], bulk_rows, 4, "BulkEntrySchedule")
    for row_idx in range(5, 5 + len(bulk_rows)):
        bulk_sheet.cell(row_idx, 2).number_format = date_fmt
        for col_idx in (6, 9, 10): bulk_sheet.cell(row_idx, col_idx).number_format = money_fmt

    # Report schedule mirrors the supplied reference's method buckets.
    pass1_rows = result.get("pass1_reference_matches", [])
    pass2_rows = result.get("pass2_date_amount_matches", [])
    count_ref = sum(m.get("category") == "Reference Matched" for m in pass1_rows)
    count_ref_date_exception = sum(m.get("category") == "Date Mismatch" for m in pass1_rows)
    count_ref_amount_exception = sum(m.get("category") == "Amount Mismatch" for m in pass1_rows)
    count_date = sum(m.get("category") == "Date & Amount Matched" for m in pass2_rows)
    count_ref_conflict = sum(m.get("category") == "Reference Mismatch" for m in pass2_rows)
    count_amount = len(result.get("pass3_amount_only_matches", []))
    group_left = sum(int(g.get("left_count", 0)) for g in result.get("grouped_matches", []))
    group_right = sum(int(g.get("right_count", 0)) for g in result.get("grouped_matches", []))
    report = add_sheet("Report", "Report · every source line by matching method", "Line counts and signed totals are derived from the two-way registers and engine allocations.")
    # Keep the supplied workpaper's navigation columns so a reviewer can move
    # from each method total straight to the evidence and its query schedule.
    method_pairs: dict[tuple[str, str], dict[str, Any]] = {}
    for side in sides:
        detail_rows = book_rows if side == "left" else bank_rows
        query_offset = 25 if side == "left" else 26
        for row_index, row in enumerate(source_rows[side]):
            source_id = _row_id(row)
            record = allocation[side].get(source_id)
            method = f"{record['label']} · review allocation" if record and record.get("group") else (record["label"] if record else "Not found")
            pair = (line_status(side, row), method)
            values = method_pairs.setdefault(pair, {"right_count": 0, "right_amount": 0.0,
                                                    "left_count": 0, "left_amount": 0.0,
                                                    "queries": set()})
            prefix = "left" if side == "left" else "right"
            values[f"{prefix}_count"] += 1
            values[f"{prefix}_amount"] += signed(row, side) or 0.0
            for qn, flag in enumerate(detail_rows[row_index][query_offset:query_offset + 9], 1):
                if flag:
                    values["queries"].add(f"Q{qn}")
    report_rows = []
    for (status, method), values in sorted(method_pairs.items(),
            key=lambda pair: ({"Matched": 0, "Matched as a set": 1, "Reversed or cancelled": 2, "Needs checking": 3}.get(pair[0][0], 9), pair[0][1].lower())):
        if values["right_count"] == 0 and values["left_count"] == 0:
            continue
        report_rows.append([method, status, values["right_count"], "", values["left_count"], "",
                            ", ".join(sorted(values["queries"])),
                            "Bank vs Books" if values["right_count"] else "",
                            "Books vs Bank" if values["left_count"] else ""])
    report_rows.append(["Total", "Total source population", len(source_rows["right"]), "",
                        len(source_rows["left"]), "", "", "", ""])
    table(report, ["How it was matched", "What we found", "Bank lines", "Bank amount", "Book entries", "Book amount", "Queries on these lines", "Go to bank lines", "Go to book lines"], report_rows, 4, "MethodReport")
    for idx in range(5, 5 + len(report_rows)):
        # Money-out and money-in columns are positive presentation values.
        # Signed movement remains separately available in column L.
        if report.cell(idx, 2).value == "Total source population":
            report.cell(idx, 4, "=SUM('Bank vs Books'!$J:$J)-SUM('Bank vs Books'!$I:$I)")
            report.cell(idx, 6, "=SUM('Books vs Bank'!$J:$J)")
        else:
            report.cell(idx, 4, f'=SUMIFS(\'Bank vs Books\'!$J:$J,\'Bank vs Books\'!$B:$B,B{idx},\'Bank vs Books\'!$AJ:$AJ,A{idx})-SUMIFS(\'Bank vs Books\'!$I:$I,\'Bank vs Books\'!$B:$B,B{idx},\'Bank vs Books\'!$AJ:$AJ,A{idx})')
            report.cell(idx, 6, f'=SUMIFS(\'Books vs Bank\'!$J:$J,\'Books vs Bank\'!$B:$B,B{idx},\'Books vs Bank\'!$AI:$AI,A{idx})')
        report.cell(idx, 4).number_format = money_fmt; report.cell(idx, 6).number_format = money_fmt
        for col in (8, 9):
            cell = report.cell(idx, col)
            if cell.value:
                cell.hyperlink = f"#'{cell.value}'!A1"
                cell.style = "Hyperlink"

    party_report = add_sheet("Report BS vs BB vs PR", "Report · bank statement, bank book and purchase register",
                             "Source coverage and outcomes across the bank statement, bank book, vendor master and purchase register.")
    party_checks = supporting.get("checks") or {}
    party_report_rows = [
        ["Bank statement vs bank book", "Line level and grouped", f"{len(matched_records)} allocated groups; {len(query_rows)} bank/book queries", "See the two directional registers and Queries"],
        ["Party / vendor master comparison", "Compared" if supporting.get("available", {}).get("vendor_master") else "Vendor master not provided",
         f"{party_checks.get('vendors_compared', 0)} parties; {party_checks.get('duplicate_vendor_codes', 0)} duplicate vendor codes",
         "Vendor codes first; name links are marked exact, likely/review, ambiguous, or unmatched"],
        ["Purchase register vs bank", "Compared" if supporting.get("available", {}).get("purchase_register") else "Purchase register not provided",
         f"Bank payments {party_checks.get('bank_payment_total', 0):,.2f}; net purchases {party_checks.get('purchase_net_total', 0):,.2f}" if supporting.get("available", {}).get("purchase_register") else "No purchase comparison performed",
         "10% / Rs 10,000 are review indicators only; no difference is auto-cleared"],
        ["Purchase register period", "Derived from statement dates" if supporting.get("available", {}).get("purchase_register") else "Not assessed",
         f"{party_checks.get('purchase_rows_outside_period', 0)} purchase rows outside statement period",
         "Outside-period invoices are excluded from period totals and listed separately"],
    ]
    table(party_report, ["Comparison", "Coverage", "Result", "Basis / limitation"], party_report_rows, 4, "FourSourceReport")

    summary_ws = add_sheet("Summary", "Bank-book reconciliation · summary and review status",
                           "Status, row counts and gross movement by finding. Review every open item before sign-off.")
    status_order = {"Matched": 0, "Matched as a set": 1, "Reversed or cancelled": 2, "Needs checking": 3}
    bucket_totals: dict[tuple[str, str], dict[str, Any]] = {}
    for side in ("right", "left"):
        for row in source_rows[side]:
            record = allocation[side].get(_row_id(row))
            status = line_status(side, row)
            finding = record["label"] if record else "Not found"
            key = (status, finding)
            bucket = bucket_totals.setdefault(key, {"right_count": 0, "right_value": 0.0,
                                                       "left_count": 0, "left_value": 0.0})
            amount = abs(signed(row, side) or 0.0)
            prefix = "left" if side == "left" else "right"
            bucket[f"{prefix}_count"] += 1
            bucket[f"{prefix}_value"] += amount
    summary_rows = []
    for (status, finding), totals in sorted(bucket_totals.items(), key=lambda item: (status_order.get(item[0][0], 9), item[0][1].lower())):
        query_no = ("Q1" if "Reversed or cancelled" in status else
                    "Q2" if status == "Matched as a set" else
                    "Q7" if finding == "Not found" else
                    "Q6" if "Amount" in finding else
                    "Q4" if "Date" in finding else
                    "Q3" if "Reference" in finding else "")
        detail = "Bank vs Books" if totals["right_count"] else "Books vs Bank"
        if totals["right_count"] and totals["left_count"]:
            detail = "Bank vs Books · Books vs Bank"
        summary_rows.append([status, finding, totals["right_count"], round(totals["right_value"], 2),
                             totals["left_count"], round(totals["left_value"], 2), detail, query_no])
    table(summary_ws, ["Status", "Result", "Bank entries", "Value of bank entries", "Book entries",
                       "Value of book entries", "Where to look", "Query no."], summary_rows, 4, "SummaryByStatus")
    for row_idx in range(5, 5 + len(summary_rows)):
        detail_cell = summary_ws.cell(row_idx, 7)
        target_sheet = "Bank vs Books" if summary_ws.cell(row_idx, 3).value else "Books vs Bank"
        detail_cell.hyperlink = f"#'{target_sheet}'!A1"
        detail_cell.style = "Hyperlink"
        query_name = summary_ws.cell(row_idx, 8).value
        if query_name:
            query_cell = summary_ws.cell(row_idx, 8)
            query_cell.hyperlink = f"#'{query_name}'!A1"
            query_cell.style = "Hyperlink"
    status_end = 4 + len(summary_rows)
    if summary_rows:
        total_row = status_end + 1
        for col, label in ((1, "All statuses"), (3, sum(r[2] for r in summary_rows)),
                           (4, round(sum(r[3] for r in summary_rows), 2)),
                           (5, sum(r[4] for r in summary_rows)),
                           (6, round(sum(r[5] for r in summary_rows), 2))):
            cell = summary_ws.cell(total_row, col, label)
            cell.font = Font(bold=True, color=navy)
            cell.fill = PatternFill("solid", fgColor="E8EDF4")
            cell.border = border
        for col in (4, 6): summary_ws.cell(total_row, col).number_format = money_fmt
        summary_ws.cell(total_row + 1, 1, "Coverage check")
        summary_ws.cell(total_row + 1, 2, "Every parsed transaction line is classified once per source.")
        summary_ws.cell(total_row + 1, 3, sum(r[2] for r in summary_rows))
        summary_ws.cell(total_row + 1, 4, "Bank lines")
        summary_ws.cell(total_row + 1, 5, sum(r[4] for r in summary_rows))
        summary_ws.cell(total_row + 1, 6, "Book entries")
        summary_ws.cell(total_row + 1, 1).font = Font(italic=True, color="596579")
        summary_ws.cell(total_row + 1, 2).font = Font(italic=True, color="596579")
        for col in (3, 5): summary_ws.cell(total_row + 1, col).font = Font(bold=True, color=navy)

    summary_metrics = [
        ["Bank transaction lines", len(source_rows["right"])], ["Book transaction entries", len(source_rows["left"])],
        ["Unique reference / narration matches", count_ref], ["Date + amount matches", count_date],
        ["Amount-only date-difference candidates", count_amount], ["Lines allocated through grouped matches · bank", group_right],
        ["Lines allocated through grouped matches · book", group_left], ["Bank lines not found in books", len(result.get("unmatched_right", []))],
        ["Book entries not found in bank", len(result.get("unmatched_left", []))],
        ["Review queries", len(result.get("verification_candidates", [])) + len(result.get("unmatched_left", [])) + len(result.get("unmatched_right", []))],
        ["Matches from the additional stages (all need review)", (result.get("additional_stages") or {}).get("matches", "Not run")],
        ["Open lines difference left unexplained", ((result.get("additional_stages") or {}).get("reconciling_items") or {}).get("proof", {}).get("unexplained", "Not assessed")],
        ["Bank net movement", summary.get("right_signed_total")], ["Book net movement", summary.get("left_signed_total")],
        ["Movement variance", summary.get("signed_total_variance")], ["Bank opening balance", summary.get("right_opening_balance")],
        ["Book opening balance", summary.get("left_opening_balance")], ["Opening balance variance", summary.get("opening_balance_variance")],
        ["Bank closing balance", summary.get("right_closing_balance")], ["Book closing balance", summary.get("left_closing_balance")],
        ["Closing balance variance", summary.get("closing_balance_variance")], ["Bank running-balance breaks", summary.get("bank_balance_failures")],
        ["Vendor master rows", party_checks.get("vendor_master_rows", "Not provided")],
        ["Purchase register rows", party_checks.get("purchase_register_rows", "Not provided")],
        ["Vendor / purchase queries", len(supporting.get("queries") or [])],
        ["Bank payments compared with purchases", party_checks.get("bank_payment_total") if supporting.get("available", {}).get("purchase_register") else "Not assessed"],
        ["Purchase register net of TDS", party_checks.get("purchase_net_total") if supporting.get("available", {}).get("purchase_register") else "Not assessed"],
    ]
    controls_start = (status_end + 4) if summary_rows else 4
    table(summary_ws, ["Question / control", "Result"], summary_metrics, controls_start, "SummaryControls")
    summary_ws.column_dimensions["A"].width = 28; summary_ws.column_dimensions["B"].width = 40
    summary_ws.column_dimensions["C"].width = 16; summary_ws.column_dimensions["D"].width = 22
    summary_ws.column_dimensions["E"].width = 16; summary_ws.column_dimensions["F"].width = 22
    summary_ws.column_dimensions["G"].width = 30; summary_ws.column_dimensions["H"].width = 13
    for idx in range(controls_start + 1, controls_start + 1 + len(summary_metrics)):
        if "amount" in str(summary_ws.cell(idx, 1).value).lower() or "movement" in str(summary_ws.cell(idx, 1).value).lower() or "balance" in str(summary_ws.cell(idx, 1).value).lower():
            summary_ws.cell(idx, 2).number_format = money_fmt
    for row_idx in range(5, 5 + len(summary_rows)):
        for col_idx in (4, 6): summary_ws.cell(row_idx, col_idx).number_format = money_fmt

    # These two views are part of the supplied KGS template: the totals bridge
    # is formula-linked to the directional schedules, while follow-up items
    # collect the checks that need an auditor's attention.
    compared = add_sheet("Compared as totals", "Bank statement and bank book · total comparison",
                         "Formula-linked totals from the two directional registers. Differences remain review items.")
    bank_end = max(3, 2 + len(bank_rows))
    book_end = max(3, 2 + len(book_rows))
    total_rows = [
        ["Money out / payments", f"=SUM('Bank vs Books'!$I$3:$I${bank_end})",
         f'=-SUMIF(\'Books vs Bank\'!$J$3:$J${book_end},"<0",\'Books vs Bank\'!$J$3:$J${book_end})', "", "Gross money out is shown as a positive value."],
        ["Money in / receipts", f"=SUM('Bank vs Books'!$J$3:$J${bank_end})",
         f'=SUMIF(\'Books vs Bank\'!$J$3:$J${book_end},">0",\'Books vs Bank\'!$J$3:$J${book_end})', "", "Source lines allocated once or listed as unmatched."],
        ["Net movement", f"=SUM('Bank vs Books'!$J$3:$J${bank_end})-SUM('Bank vs Books'!$I$3:$I${bank_end})",
         f"=SUM('Books vs Bank'!$J$3:$J${book_end})", "", "Signed bank-account movement from each source."],
        ["Transaction lines", f"=COUNTA('Bank vs Books'!$A$3:$A${bank_end})",
         f"=COUNTA('Books vs Bank'!$A$3:$A${book_end})", "", "Count of dated transaction rows included in reconciliation."],
        ["Opening balance", summary.get("right_opening_balance"), summary.get("left_opening_balance"), "",
         "Read from source control rows when identified."],
        ["Closing balance", summary.get("right_closing_balance"), summary.get("left_closing_balance"), "",
         "Read from source control rows when identified."],
    ]
    table(compared, ["Control", "Bank statement", "Bank book", "Bank less book", "Basis"], total_rows, 4, "ComparedAsTotals")
    for row_idx in range(5, 5 + len(total_rows)):
        compared.cell(row_idx, 4, f"=B{row_idx}-C{row_idx}")
        if row_idx in (5, 6, 7, 9, 10):
            for col_idx in (2, 3, 4): compared.cell(row_idx, col_idx).number_format = money_fmt
    compared["A12"] = "Grouped and batch source lines"
    compared["A12"].font = Font(bold=True, color=teal, size=12)
    compared["A13"] = "Every source line included in a grouped total is listed below. Grouped agreement is a total-level check and does not confirm individual allocation."
    compared.merge_cells("A13:L13")
    compared["A13"].alignment = Alignment(wrap_text=True, vertical="top")
    grouped_source_rows = []
    for number, group in enumerate(result.get("grouped_matches", []), 1):
        method = group.get("method", group.get("category", "Grouped allocation"))
        for side, label, members in (("left", "Bank book", group.get("left_records", [])),
                                     ("right", "Bank statement", group.get("right_records", []))):
            for row in members:
                if not isinstance(row, dict):
                    continue
                amount = signed(row, side)
                grouped_source_rows.append([
                    f"G{number}", method, label,
                    display_ids[side].get(_row_id(row), _row_id(row)),
                    date_text(row, side), ref_text(row, side) or voucher_text(row, side),
                    party_text(row, side), narr_text(row, side),
                    abs(amount) if amount is not None and amount < 0 else None,
                    amount if amount is not None and amount > 0 else None,
                    amount, "Review the full set; group total is not individual-level proof.",
                ])
    table(compared, ["Group", "Method", "Source", "Source row", "Date", "Reference / voucher", "Party",
                     "Narration", "Money out", "Money in", "Signed amount", "Review note"],
          grouped_source_rows or [["No grouped or batch source lines identified by the current rules"] + [""] * 11],
          14, "ComparedAsTotalsDetail")
    for row_idx in range(15, 15 + len(grouped_source_rows)):
        compared.cell(row_idx, 5).number_format = date_fmt
        for col_idx in (9, 10, 11): compared.cell(row_idx, col_idx).number_format = money_fmt

    things = add_sheet("Things to check", "Things to check · review queue",
                       "Every open source line is listed with its date, reference, amount, result and reason. Supporting-source questions link to Vendor Queries.")
    things_rows: list[list[Any]] = []
    query_detail_by_line: dict[tuple[str, str], dict[str, Any]] = {}
    tolerance_for_review = float(parameters.get("amount_tolerance", 0.01))

    def review_section(query: dict[str, Any]) -> tuple[str, str]:
        criteria = " ".join(str(x) for x in (query.get("criteria") or [])).lower()
        combination = " ".join(str(x) for x in (query.get("matching_combinations") or [])).lower()
        status = str(query.get("status") or "").lower()
        variance = query.get("amount_variance")
        if "not_found_on_other_side" in status or "unmatched source line" in criteria:
            side = "right" if query.get("right_row_number") and not query.get("left_row_number") else "left"
            return ("A" if side == "right" else "B"), side
        if any(term in combination for term in ("reversal", "return", "cancel")):
            return "G", "both"
        if "reference" in criteria or "reference" in combination:
            return "C", "both"
        if ("date differs" in combination or "unique_amount_only" in status
                or query.get("match_type") == "unique_amount_only_review_candidate"
                or (query.get("left_date") and query.get("right_date")
                    and query.get("left_date") != query.get("right_date")
                    and query.get("left_amount") == query.get("right_amount"))):
            return "E", "both"
        try:
            delta = abs(float(variance)) if variance not in (None, "") else 0.0
        except (TypeError, ValueError):
            delta = 0.0
        if delta > tolerance_for_review:
            return ("D" if delta <= max(tolerance_for_review, 10.0) else "C"), "both"
        if "group" in combination:
            return "G", "both"
        if "account" in combination or "ifsc" in combination:
            return "F", "both"
        return "Review", "both"

    def remember_review_line(side: str, row: dict[str, Any], section: str, finding: str, why: str) -> None:
        row_id = _row_id(row)
        key = (side, row_id)
        current = query_detail_by_line.get(key)
        if current:
            if why and why not in current["why"]:
                current["why"] += " | " + why
            if current["section"] == "Review" and section != "Review":
                current["section"] = section
            return
        amount = signed(row, side)
        query_detail_by_line[key] = {
            "section": section,
            "side": "Bank statement" if side == "right" else "Bank book",
            "source_row": row.get("source_row", row.get("__source_row__", row_id)),
            "date": date_text(row, side),
            "reference": ref_text(row, side) or voucher_text(row, side),
            "party_or_narration": party_text(row, side) or narr_text(row, side),
            "amount": abs(amount) if amount is not None else None,
            "money": "Money in" if amount is not None and amount > 0 else "Money out" if amount is not None and amount < 0 else "",
            "result": finding,
            "why": why,
        }

    for query in result.get("verification_candidates", []):
        section, affected = review_section(query)
        criteria = ", ".join(str(x) for x in (query.get("criteria") or []))
        combination = "; ".join(str(x) for x in (query.get("matching_combinations") or []))
        finding = str(query.get("review_reason") or query.get("status") or "Review required")
        why = "; ".join(x for x in (criteria, combination) if x) or "Confirm against the original source evidence."
        for side in ("left", "right") if affected == "both" else (affected,):
            source_row = query.get(side)
            if isinstance(source_row, dict):
                remember_review_line(side, source_row, section, finding, why)

    for side, unmatched in (("left", result.get("unmatched_left", [])), ("right", result.get("unmatched_right", []))):
        for row in unmatched:
            if isinstance(row, dict):
                section = "B" if side == "left" else "A"
                remember_review_line(side, row, section, "Not found",
                                     "No allocation found on the other source. Investigate timing, omitted postings, or source completeness.")

    for group in result.get("grouped_matches", []):
        method = str(group.get("method") or group.get("category") or "Grouped allocation")
        why = f"Grouped total only ({method}); verify every constituent source line before allocation."
        for side, members in (("left", group.get("left_records", [])), ("right", group.get("right_records", []))):
            for row in members:
                if isinstance(row, dict):
                    remember_review_line(side, row, "G", "Grouped allocation — review constituent lines", why)

    for key in sorted(query_detail_by_line, key=lambda k: (k[0], str(query_detail_by_line[k]["date"]), str(k[1]))):
        item = query_detail_by_line[key]
        things_rows.append([item["section"], item["side"], item["source_row"], item["date"], item["reference"],
                            item["party_or_narration"], item["amount"], item["money"], item["result"], item["why"]])

    for label, key in (("Opening balance", "opening_balance_variance"), ("Closing balance", "closing_balance_variance")):
        variance = summary.get(key)
        if variance is None:
            things_rows.append(["Control", "Both sources", "Not available", "", "", "", None, "", label,
                                "The control balance could not be identified in both sources."])
        elif abs(float(variance)) > float(parameters.get("amount_tolerance", 0.01)):
            things_rows.append(["Control", "Both sources", "", "", "", "", abs(float(variance)), "", label,
                                "Investigate the source control balances and reporting period."])
    support_queries = supporting.get("queries") or []
    if support_queries:
        things_rows.append(["Vendor / purchase", "Supporting sources", len(support_queries), "", "", "", None, "",
                            "See Vendor Queries", f"{len(support_queries)} source-level questions are listed separately on Vendor Queries."])
    for failure in (result.get("bank_balance_check") or {}).get("failures", []):
        things_rows.append(["Control", "Bank statement", failure.get("source_row", ""), failure.get("date", ""), "", "",
                            failure.get("variance"), "", "Running balance differs",
                            f"Expected {failure.get('expected_balance')}; observed {failure.get('observed_balance')}; variance {failure.get('variance')}."])
    if not things_rows:
        things_rows.append(["No items flagged", "Deterministic checks", 0, "", "", "", None, "", "No items flagged",
                            "Review the source registers and control totals before concluding the reconciliation."])
    things["A3"] = "A / B are unmatched source lines. C–F are exceptions. G is grouped allocation review. Vendor and purchase questions are listed separately on Vendor Queries."
    things.merge_cells("A3:J3")
    things["A3"].alignment = Alignment(wrap_text=True, vertical="top")
    things["A3"].font = Font(italic=True, color="596579")
    section_labels = [
        ("A", "On the bank statement and not in the books"),
        ("B", "In the books and not on the bank statement"),
        ("C", "Reference, amount or party difference"),
        ("D", "Small amount difference"),
        ("E", "Same amount with a different date"),
        ("F", "Possible wrong bank account"),
        ("G", "Grouped allocation · check each constituent line"),
        ("Control", "Opening, closing or running-balance controls"),
        ("Vendor / purchase", "Supporting-source questions · full list on Vendor Queries"),
        ("Review", "Other review items"),
    ]
    summary_header_row = 5
    first_detail_by_section: dict[str, int] = {}
    for detail_row_index, detail_row in enumerate(things_rows, 20):
        first_detail_by_section.setdefault(str(detail_row[0]), detail_row_index)
    for col, label in enumerate(("Section", "What it is", "Entries", "Value", "Where the list is"), 1):
        cell = things.cell(summary_header_row, col, label)
        cell.fill = header_fill; cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    section_first_detail_row = 20
    section_last_detail_row = section_first_detail_row + len(things_rows) - 1
    for offset, (code, description) in enumerate(section_labels, summary_header_row + 1):
        row_idx = offset
        things.cell(row_idx, 1, code)
        things.cell(row_idx, 2, description)
        things.cell(row_idx, 3, f'=COUNTIF($A${section_first_detail_row}:$A${max(section_first_detail_row, section_last_detail_row)},A{row_idx})')
        things.cell(row_idx, 4, f'=SUMIF($A${section_first_detail_row}:$A${max(section_first_detail_row, section_last_detail_row)},A{row_idx},$G${section_first_detail_row}:$G${max(section_first_detail_row, section_last_detail_row)})')
        things.cell(row_idx, 5, "Detailed review list below" if code != "Vendor / purchase" else "Open Vendor Queries")
        target_row = first_detail_by_section.get(code, section_first_detail_row)
        things.cell(row_idx, 5).hyperlink = "#'Vendor Queries'!A1" if code == "Vendor / purchase" else f"#'Things to check'!A{target_row}"
        things.cell(row_idx, 5).style = "Hyperlink"
        for col_idx in range(1, 6):
            cell = things.cell(row_idx, col_idx)
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if row_idx % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F6F8FB")
    total_summary_row = summary_header_row + 1 + len(section_labels)
    things.cell(total_summary_row, 1, "Total")
    things.cell(total_summary_row, 3, f"=SUM(C{summary_header_row + 1}:C{total_summary_row - 1})")
    things.cell(total_summary_row, 4, f"=SUM(D{summary_header_row + 1}:D{total_summary_row - 1})")
    for col_idx in range(1, 6):
        cell = things.cell(total_summary_row, col_idx)
        cell.fill = PatternFill("solid", fgColor="E8EDF4")
        cell.font = Font(bold=True, color=navy)
        cell.border = border
    things.cell(total_summary_row, 4).number_format = money_fmt
    things["A17"] = "Detailed review list"
    things["A17"].font = Font(bold=True, color=teal, size=12)
    things.merge_cells("A18:J18")
    things["A18"] = "Each source line is listed once. Resolve each item against the original evidence; grouped totals do not confirm individual allocation."
    things["A18"].alignment = Alignment(wrap_text=True, vertical="top")
    things["A18"].font = Font(italic=True, color="596579")
    things_rows = things_rows or [["No items flagged", "Deterministic checks", 0, "", "", "", None, "", "No items flagged",
                                    "Review the source registers and control totals before concluding the reconciliation."]]
    detail_end = table(things, ["Section", "Side", "Source row", "Date", "Reference or voucher", "Party or narration",
                                "Amount", "Money", "Result", "Why we say so"], things_rows, 19, "ThingsToCheck")
    section_first_detail_row = 20
    section_last_detail_row = max(section_first_detail_row, detail_end)
    for row_idx in range(section_first_detail_row, section_first_detail_row + len(things_rows)):
        things.cell(row_idx, 4).number_format = date_fmt
        things.cell(row_idx, 7).number_format = money_fmt
        if things.cell(row_idx, 9).value == "See Vendor Queries":
            things.cell(row_idx, 9).hyperlink = "#'Vendor Queries'!A1"
            things.cell(row_idx, 9).style = "Hyperlink"
    # Keep formulas pointed at the actual detail rows when the review list is empty.
    for row_idx in range(summary_header_row + 1, summary_header_row + 1 + len(section_labels)):
        things.cell(row_idx, 3, f'=COUNTIF($A${section_first_detail_row}:$A${section_last_detail_row},A{row_idx})')
        things.cell(row_idx, 4, f'=SUMIF($A${section_first_detail_row}:$A${section_last_detail_row},A{row_idx},$G${section_first_detail_row}:$G${section_last_detail_row})')
    for col, width in {"A": 18, "B": 26, "C": 14, "D": 16, "E": 27, "F": 38, "G": 16, "H": 13, "I": 38, "J": 72}.items():
        things.column_dimensions[col].width = width

    # Review and grouped schedules keep non-deterministic allocations visible.
    queries = add_sheet("Queries", "Queries · items requiring confirmation", "Candidates do not become verified audit conclusions until corroborated by the original evidence.")
    table(queries, ["Status", "Confidence", "Criteria", "Combination", "Book row", "Book date", "Book amount", "Book narration", "Bank row", "Bank date", "Bank amount", "Bank narration", "Variance", "Action"], query_rows, 4, "ReconciliationQueries")
    groups = add_sheet("Groups", "Groups · exact set allocations", "Grouped totals are separately identified; check constituent rows and allocation evidence.")
    group_rows = []
    for number, group in enumerate(result.get("grouped_matches", []), 1):
        lefts, rights = group.get("left_records", []), group.get("right_records", [])
        group_rows.append([number, group.get("date"), group.get("method", group.get("category", "")),
            ", ".join(display_ids["left"].get(_row_id(r), _row_id(r)) for r in lefts), len(lefts), group.get("left_total"),
            ", ".join(display_ids["right"].get(_row_id(r), _row_id(r)) for r in rights), len(rights), group.get("right_total"), group.get("variance"),
            "Review the underlying lines; group total does not prove individual allocation"])
    table(groups, ["Group", "Date", "Method", "Book source rows", "Book lines", "Book total", "Bank source rows", "Bank lines", "Bank total", "Variance", "Review note"], group_rows, 4, "ReconciliationGroups")
    for ws in (queries, groups):
        for row_idx in range(5, ws.max_row + 1):
            for col_idx in range(1, ws.max_column + 1):
                if any(x in str(ws.cell(4, col_idx).value or "").lower() for x in ("amount", "variance", "total")):
                    ws.cell(row_idx, col_idx).number_format = money_fmt

    # Matching-method schedules follow the supplied workbook's Q1–Q9 scheme.
    # Empty schedules state that no lines were identified by current rules.
    def query_sheet(name: str, title_text: str, note: str, selected: list[list[Any]]):
        ws = add_sheet(name, title_text, note)
        rows = selected or [["No items identified by the current deterministic rules"] + [""] * 13]
        table(ws, ["Status", "Confidence", "Criteria", "Combination", "Book row", "Book date", "Book amount", "Book narration",
                   "Bank row", "Bank date", "Bank amount", "Bank narration", "Variance", "Action"], rows, 5,
              re.sub(r"[^A-Za-z0-9_]", "", name) + "Schedule")
        return ws

    def query_has(*terms: str):
        return [q for q in query_rows if any(term in (" ".join(str(x or "") for x in q[:4])).lower() for term in terms)]

    q1 = query_has("reversal", "return", "cancel")
    q2 = [["GROUPED_REVIEW", "", "group allocation", str(g.get("method", "")),
           ", ".join(display_ids["left"].get(_row_id(r), _row_id(r)) for r in g.get("left_records", [])),
           g.get("date"), g.get("left_total"), "", ", ".join(display_ids["right"].get(_row_id(r), _row_id(r)) for r in g.get("right_records", [])),
           g.get("date"), g.get("right_total"), "", g.get("variance"), "Check the constituent lines; the set total does not prove allocation"]
          for g in result.get("grouped_matches", [])]
    q3 = query_has("reference")
    q4 = query_has("date")
    q5 = query_has("party", "name", "narration")
    q6 = [q for q in query_rows if q[12] not in (None, "", 0, 0.0)]
    q7 = [q for q in query_rows if q[0] == "NOT_FOUND_ON_OTHER_SIDE"]
    q8 = [row for row in q2 if "cheque" in str(row[3]).lower()]
    q9 = [row for row in q2 if "journal" in str(row[3]).lower() or "inter-account" in str(row[3]).lower()]
    query_sheet("Q1", "Q1 · Reversal or cancellation", "Potential reversal or returned-payment items. A cancellation is only cleared when both sides and the net amount are supported.", q1)
    query_sheet("Q2", "Q2 · Group entry", "Exact grouped totals; review every listed line before allocating the batch to individual transactions.", q2)
    query_sheet("Q3", "Q3 · Reference missing or differs", "Reference exceptions and pairs requiring a reference check.", q3)
    query_sheet("Q4", "Q4 · Date does not agree", "Date-window and date-difference items that require timing confirmation.", q4)
    query_sheet("Q5", "Q5 · Party name", "Party/narration identity checks. A narration match is supporting evidence, not a vendor master.", q5)
    query_sheet("Q6", "Q6 · Amount does not agree", "Amount exceptions requiring investigation.", q6)
    query_sheet("Q7", "Q7 · Not found on the other side", "Source lines not allocated to the other source.", q7)
    query_sheet("Q8", "Q8 · Cheque banked in a batch", "Cheque-batch lines identified through the book's method-of-payment field and exact grouped total.", q8)
    query_sheet("Q9", "Q9 · Journal between bank ledgers", "Inter-account journal transfers are only reported when the source fields support that conclusion.", q9)

    mapped = add_sheet("Mapped lines", "Mapped lines · one-to-one and grouped allocations", "Every source row maps to one line or one group; grouped rows are shown separately.")
    mapped_rows = []
    for record in matched_records:
        match = record["match"]
        lefts, rights = record["left"], record["right"]
        if record.get("group"):
            category = f"{record['label']} · review allocation"
        else:
            category = record["label"]
        l0 = lefts[0] if lefts else {}; r0 = rights[0] if rights else {}
        mapped_rows.append([category, ", ".join(display_ids["left"].get(_row_id(x), _row_id(x)) for x in lefts),
            ", ".join(display_ids["right"].get(_row_id(x), _row_id(x)) for x in rights),
            date_text(l0, "left") if l0 else "", date_text(r0, "right") if r0 else "",
            match.get("left_amount", match.get("left_total")), match.get("right_amount", match.get("right_total")),
            match.get("variance", 0), match.get("review_reason", ""), match.get("confirmation_required", False)])
    table(mapped, ["How it was matched", "Book line(s)", "Bank line(s)", "Book date", "Bank date", "Book amount", "Bank amount", "Variance", "Review reason", "Confirmation required"], mapped_rows, 4, "MappedLines")
    for ri in range(5, 5 + len(mapped_rows)):
        for ci in (6, 7, 8): mapped.cell(ri, ci).number_format = money_fmt

    reversals = add_sheet("Reversals", "Reversals · cancellation candidates", "Only methods explicitly classified as reversal/return are included.")
    reversal_rows = [row for row in q2 if any(term in str(row[3]).lower() for term in ("reversal", "return", "cancel"))]
    table(reversals, ["Status", "Confidence", "Criteria", "Combination", "Book row", "Book date", "Book amount", "Book narration",
                      "Bank row", "Bank date", "Bank amount", "Bank narration", "Variance", "Action"],
          reversal_rows or [["No reversal groups identified by the current rules"] + [""] * 13], 4, "ReversalSchedule")
    cheque_deposits = add_sheet("Cheque deposits", "Cheque deposits · book receipts against clearing batches",
                                "This schedule uses the explicit Method of payment field where available.")
    method_field = next((c for c in (source_rows["left"][0].keys() if source_rows["left"] else [])
                         if re.search(r"method.*payment|payment.*method", c.lower())), None)
    cheque_rows = []
    if method_field:
        for row in source_rows["left"]:
            if "cheque" not in str(row.get(method_field) or "").lower(): continue
            rid = _row_id(row)
            record = allocation["left"].get(rid)
            if record and record.get("group"):
                cheque_rows.append([display_ids["left"].get(rid, rid), date_text(row, "left"), signed(row, "left"),
                    str(row.get(method_field)), record["label"], match_for_left.get(rid, ""), "Review batch support and deposit slip"])
    table(cheque_deposits, ["Book entry", "Date", "Book receipt", "Method", "Finding", "Bank line / group", "Action"],
          cheque_rows or [["No exact cheque batch allocation identified"] + [""] * 6], 4, "ChequeDepositSchedule")

    party = add_sheet("Party bank vs books vs master", "Party comparison · statement, book and master",
                      "Four-source party schedule. Narration text is evidence for review, not proof of vendor identity.")
    party_source_rows = []
    for v in supporting.get("vendor_rows") or []:
        party_source_rows.append([v.get("vendor_code"), v.get("bank_party"), v.get("book_party"), v.get("master_name"),
            v.get("register_name"), v.get("bank_payment"), v.get("book_payment"),
            round(float(v.get("bank_payment", 0) or 0) - float(v.get("book_payment", 0) or 0), 2),
            v.get("bank_receipt"), v.get("book_receipt"), v.get("book_master_status"),
            v.get("bank_master_status"), v.get("account_status"), v.get("purchase_status"),
            v.get("payment_purchase_variance"), v.get("bank_rows_text"), v.get("book_rows_text"),
            v.get("purchase_rows_text"), " ".join(v.get("queries") or [])])
    if not party_source_rows:
        note = "No vendor master or purchase register was supplied; no party-level four-source comparison was performed."
        party_source_rows = [[note] + [""] * 18]
    table(party, ["Vendor code", "Bank party", "Book party", "Vendor master name", "Purchase register name",
                  "Bank payments", "Book payments", "Bank less book", "Bank receipts", "Book receipts",
                  "Book ↔ master", "Bank ↔ master", "Account / IFSC", "Purchase comparison", "Bank less net purchase",
                  "Bank source rows", "Book source rows", "Purchase source rows", "Review query"],
          party_source_rows, 4, "FourSourcePartyComparison")
    for ri in range(5, 5 + len(party_source_rows)):
        for ci in (6, 7, 8, 9, 10, 15): party.cell(ri, ci).number_format = money_fmt

    purchases = add_sheet("Purchase register vs bank", "Purchase register vs bank payments",
                          "Invoice value is reduced by TDS. A 10% / Rs 10,000 threshold flags review only and does not clear a difference.")
    purchase_rows = []
    for p in supporting.get("purchase_comparison") or []:
        purchase_rows.append([p.get("vendor_code"), p.get("party"), p.get("bank_payment"), p.get("book_payment"),
            p.get("purchase_gross"), p.get("tds"), p.get("purchase_net"), p.get("variance_bank_less_purchase"),
            p.get("status"), p.get("priority"), p.get("bank_rows"), p.get("book_rows"), p.get("purchase_rows"), p.get("queries")])
    if not supporting.get("available", {}).get("purchase_register"):
        purchase_rows = [["", "Purchase register not provided; no payment-to-purchase comparison was performed."] + [""] * 12]
    table(purchases, ["Vendor code", "Party / supplier", "Bank payments", "Book payments", "Invoice gross", "TDS",
                      "Net purchases", "Bank less net purchases", "Result", "Priority", "Bank rows", "Book rows",
                      "Purchase rows", "Query / action"], purchase_rows, 4, "PurchaseRegisterComparison")
    for ri in range(5, 5 + len(purchase_rows)):
        for ci in (3, 4, 5, 6, 7, 8): purchases.cell(ri, ci).number_format = money_fmt

    vendor_queries = add_sheet("Vendor Queries", "Vendor and purchase queries",
                               "Each identity, bank-account, period, or purchase variance question is listed separately.")
    support_queries = supporting.get("queries") or []
    vendor_query_rows = [[i + 1, q.get("priority", "Review"), q.get("source", "Vendor / purchase register"),
                          q.get("vendor_code", ""), q.get("party", ""), q.get("bank_rows", ""),
                          q.get("book_rows", ""), q.get("purchase_rows", ""), q.get("query", "")]
                         for i, q in enumerate(support_queries)]
    if not vendor_query_rows:
        vendor_query_rows = [[1, "Not assessed", "Vendor / purchase register", "", "", "", "", "",
                              "No supporting-source queries: vendor master and purchase register were not provided, or no issues were returned by the available checks."]]
    table(vendor_queries, ["No.", "Priority", "Source", "Vendor code", "Party", "Bank rows", "Book rows", "Purchase rows", "Query / action"],
          vendor_query_rows, 4, "VendorPurchaseQueries")

    if supporting.get("available", {}).get("vendor_master"):
        master_sheet = add_sheet("Vendor master source", "Vendor master · mapped source rows",
                                 "Selected fields read from the supplied vendor master. Duplicate codes require resolution.")
        table(master_sheet, ["Source row", "Vendor code", "Vendor name", "Bank account", "IFSC", "Bank name", "Master check"],
              [[r.get(k) for k in ("source_row", "vendor_code", "vendor_name", "bank_account", "ifsc", "bank_name", "master_check")]
               for r in supporting.get("vendor_master_source", [])], 4, "VendorMasterSource")
    if supporting.get("available", {}).get("purchase_register"):
        register_sheet = add_sheet("Purchase register source", "Purchase register · mapped source rows",
                                   "Source rows retained for traceability. Rows outside the bank statement period are excluded from the comparison totals.")
        source_register = list(supporting.get("purchase_register_source", []))
        source_register.extend({**r, "period_result": "Outside statement period — excluded"}
                               for r in supporting.get("purchase_rows_outside_period", []))
        table(register_sheet, ["Source row", "Invoice date", "Vendor code", "Supplier", "Invoice reference", "Entry type",
                               "Gross value", "TDS", "Net payable", "Vendor master link", "Match basis", "Period result"],
              [[r.get("source_row"), r.get("date"), r.get("vendor_code"), r.get("supplier"), r.get("invoice_reference"),
                r.get("entry_type"), r.get("gross_value", r.get("gross")), r.get("tds"), r.get("net_payable"),
                r.get("vendor_master_status"), r.get("match_basis"), r.get("period_result", "Included")]
               for r in source_register], 4, "PurchaseRegisterSource")
        for ri in range(5, 5 + len(source_register)):
            for ci in (7, 8, 9): register_sheet.cell(ri, ci).number_format = money_fmt

    # Source-derived transaction schedules for reproducibility.
    for side, sheet_name, title_text in (("right", "Bank statement working", "Bank statement working · normalized lines"),
                                         ("left", "Bank book working", "Bank book working · normalized lines")):
        ws = add_sheet(sheet_name, title_text, f"Source rows selected from {(metadata.get(side) or {}).get('file', 'the loaded evidence')}.")
        raw = source_rows[side]
        headers = ["Source row", "Date", "Reference", "Narration", "Signed amount", "Match status", "Other-side rows", "Review flags"]
        rows = []
        for n, row in enumerate(raw, 1):
            source_id = _row_id(row, n); rid = display_ids[side].get(source_id, source_id); rec = allocation[side].get(source_id)
            rows.append([str(row.get("source_row", row.get("__source_row__", n))), date_text(row, side), ref_text(row, side), narr_text(row, side), signed(row, side),
                rec["label"] if rec else "Not found",
                match_for_left.get(source_id, "") if side == "left" else match_for_right.get(source_id, ""),
                "; ".join(query_by_source[side].get(source_id, []))])
        table(ws, headers, rows, 4, "BankSourceLines" if side == "right" else "BookSourceLines")
        for ri in range(5, 5 + len(rows)):
            ws.cell(ri, 2).number_format = date_fmt; ws.cell(ri, 5).number_format = money_fmt

    # Compact read-only source extracts, retaining all original parsed columns.
    for side, sheet_name in (("right", "Bank statement (combined)"), ("left", "Bank book (combined)")):
        ws = add_sheet(sheet_name, sides[side] + " source · parsed transactions", "Transaction rows used by reconciliation, in date order; opening, closing and blank control rows are excluded from this population.")
        raw = source_rows[side]
        cols = list(dict.fromkeys(k for row in raw[:50] for k in row.keys())) if raw else ["No parsed rows"]
        table(ws, cols, [[row.get(c) for c in cols] for row in raw], 4,
              "BankCombinedSource" if side == "right" else "BookCombinedSource")

    checks = add_sheet("Checks we ran", "Checks · reconciliation controls", "Only checks available from the deterministic result are reported here.")
    used_ids = {side: [ _row_id(r) for record in matched_records for r in record[side] if isinstance(r, dict)] for side in sides}
    check_rows = [
        ["Every bank source transaction is allocated once or remains unmatched", len(source_rows["right"]),
         "Yes" if len(used_ids["right"]) + len(result.get("unmatched_right", [])) == len(source_rows["right"]) and len(used_ids["right"]) == len(set(used_ids["right"])) else "Review"],
        ["Every book source transaction is allocated once or remains unmatched", len(source_rows["left"]),
         "Yes" if len(used_ids["left"]) + len(result.get("unmatched_left", [])) == len(source_rows["left"]) and len(used_ids["left"]) == len(set(used_ids["left"])) else "Review"],
        ["Net movement agrees between the two source populations", summary.get("signed_total_variance"),
         "Yes" if abs(float(summary.get("signed_total_variance") or 0)) <= float(parameters.get("amount_tolerance", 0.01)) else "Review"],
        ["Opening balances agree", summary.get("opening_balance_variance"),
         "Yes" if summary.get("opening_balance_variance") is not None and abs(float(summary["opening_balance_variance"])) <= 0.01 else "Not available / Review"],
        ["Closing balances agree", summary.get("closing_balance_variance"),
         "Yes" if summary.get("closing_balance_variance") is not None and abs(float(summary["closing_balance_variance"])) <= 0.01 else "Not available / Review"],
        ["Bank running balance continuity", result.get("bank_balance_check", {}).get("rows_tested"),
         "Yes" if not result.get("bank_balance_check", {}).get("failure_count", 0) else "Review"],
    ]
    table(checks, ["Check", "Result / lines checked", "Agreed"], check_rows, 4, "ControlChecks")
    verification = add_sheet("Verification", "Verification · independent result checks", "A concise set of control checks is shown; no unrun checker is represented as completed.")
    ver_rows = [[i + 1, row[0], row[1], row[2]] for i, row in enumerate(check_rows)]
    table(verification, ["No.", "Check performed", "Evidence / result", "Outcome"], ver_rows, 4, "VerificationChecks")

    files = add_sheet("Files used", "Files and parsing information", "Selected workbook sheet and header row are recorded for repeatability.")
    file_rows = []
    for side, label in (("left", "Bank book"), ("right", "Bank statement"),
                        ("vendor_master", "Vendor master"), ("purchase_register", "Purchase register")):
        meta = metadata.get(side) or {}
        if not meta:
            continue
        rows = source_rows.get(side, [])
        dates = [date_text(r, side) for r in rows if date_text(r, side)] if side in sides else []
        file_rows.append([label, meta.get("file", ""), meta.get("sheet_name", ""), meta.get("header_row", ""),
                          meta.get("row_count", len(rows)), len(rows) if side in sides else "—",
                          min(dates, default=""), max(dates, default="")])
    table(files, ["Source", "File", "Sheet", "Header row", "Parsed rows", "Transaction rows", "First date", "Last date"], file_rows, 4, "SourceFiles")

    statement_status = add_sheet("Bank Statement Status", "Bank statement status · file and continuity checks",
                                 "Statement-level control totals and running-balance checks available from the selected source.")
    statement_status_rows = [["Statement file", (metadata.get("right") or {}).get("file", "")],
        ["Worksheet selected", (metadata.get("right") or {}).get("sheet_name", "")],
        ["Header row", (metadata.get("right") or {}).get("header_row", "")],
        ["Transaction lines", len(source_rows["right"])],
        ["Opening balance", summary.get("right_opening_balance")],
        ["Closing balance", summary.get("right_closing_balance")],
        ["Running-balance lines checked", result.get("bank_balance_check", {}).get("rows_tested")],
        ["Running-balance breaks", result.get("bank_balance_check", {}).get("failure_count")]]
    table(statement_status, ["Statement control", "Result"], statement_status_rows, 4, "BankStatementStatus")
    for ri in (9, 10): statement_status.cell(ri, 2).number_format = money_fmt

    reco = add_sheet("Bank Book Reco", "Bank book reconciliation · balance bridge",
                     "The bridge starts from the statement closing balance and adjusts for items recorded on only one side.")
    book_only = [signed(row, "left") or 0.0 for row in result.get("unmatched_left", [])]
    bank_only = [signed(row, "right") or 0.0 for row in result.get("unmatched_right", [])]
    book_receipts_only = round(sum(max(0.0, value) for value in book_only), 2)
    book_payments_only = round(sum(max(0.0, -value) for value in book_only), 2)
    bank_receipts_only = round(sum(max(0.0, value) for value in bank_only), 2)
    bank_payments_only = round(sum(max(0.0, -value) for value in bank_only), 2)
    opening_difference = summary.get("opening_balance_variance")
    bridge = [
        ["Balance as per bank statement", summary.get("right_closing_balance"), "Closing balance from statement control rows"],
        ["Add: receipts in book, not in statement", book_receipts_only, "Unmatched positive book movements"],
        ["Less: payments in book, not in statement", book_payments_only, "Unmatched negative book movements"],
        ["Less: receipts in statement, not in book", bank_receipts_only, "Unmatched positive bank movements"],
        ["Add: payments in statement, not in book", bank_payments_only, "Unmatched negative bank movements"],
        ["Add / (less): opening balance difference", opening_difference, "Book opening balance less bank opening balance"],
        ["Book closing balance as worked from statement", None, "Formula from statement close and the adjustments above"],
        ["Balance as per bank book", summary.get("left_closing_balance"), "Closing balance from book control rows"],
        ["Difference not explained", None, "Calculated bridge balance less recorded book closing balance"],
        ["Bank running-balance rows checked", result.get("bank_balance_check", {}).get("rows_tested"), ""],
        ["Bank running-balance breaks", result.get("bank_balance_check", {}).get("failure_count"), ""],
    ]
    table(reco, ["Balance bridge item", "Amount / result", "Basis"], bridge, 4, "BalanceBridge")
    if summary.get("right_closing_balance") is not None and opening_difference is not None:
        reco.cell(11, 2, "=B5+B6-B7-B8+B9+B10")
        expected = (float(summary["right_closing_balance"]) + book_receipts_only - book_payments_only
                    - bank_receipts_only + bank_payments_only + float(opening_difference))
        reco.cell(11, 2).number_format = money_fmt
        reco.cell(11, 2).font = Font(bold=True, color=navy)
        if summary.get("left_closing_balance") is not None:
            reco.cell(13, 2, "=B11-B12")
            reco.cell(13, 2).number_format = money_fmt
            reco.cell(13, 2).font = Font(bold=True, color=navy)
    else:
        expected = None
        reco.cell(11, 2, "Not available — opening and closing controls are required")
    for ri in range(5, 5 + len(bridge)):
        if any(term in str(reco.cell(ri, 1).value).lower() for term in ("balance", "movement", "difference", "payment", "receipt")):
            if ri not in (11, 13): reco.cell(ri, 2).number_format = money_fmt


    # Additional matching stages and the description of every open line; every serial links to its row in the two registers.
    extra = result.get("additional_stages") or {}
    stage_groups = [g for g in result.get("grouped_matches", []) if g.get("stage")]
    stage_pairs = [m for m in result.get("pass1_reference_matches", []) if m.get("stage")]
    stage_info = {
        "cheque_number": ("Cheque number and amount", "The cheque number on the bank narration (CLG/…/number) equals the book's cheque number and the amounts agree."),
        "narration_components": ("Amounts written in the book narration", "Every amount the clerk wrote into the book narration was found as its own bank line, and they add up to the entry."),
        "bank_line_many_books": ("One bank line, several book entries", "Book entries within 0, 2 or 7 days (21 and 45 days when the party agrees) add up to the bank line exactly; ties are refused."),
        "book_entry_many_bank_lines": ("One book entry, several bank lines", "Bank lines within two days of each other add up to the book entry; narrowed by party or the kind of payment."),
        "part_payments": ("Part payments", "One book entry of Rs 1,000 or more is paid in exactly two bank lines of the same kind; only one such pair may exist."),
        "deposit_batch": ("Deposit batches", "Consecutive receipts, in the order booked, add up to one unitemised bank credit (up to two receipts left out)."),
    }
    serial_to_row = {"BB": ("Books vs Bank", "left"), "BS": ("Bank vs Books", "right")}

    def serial_ids(side: str, rows: list[Any]) -> str:
        return ", ".join(display_ids[side].get(_row_id(r), _row_id(r)) for r in rows if isinstance(r, dict))

    def link_cells(ws: Any, first_row: int, last_row: int, columns: tuple[int, ...]) -> None:
        link_style = style_of(ws, Font(name="Calibri", size=10, color="0563C1", underline="single"))
        for row_idx in range(first_row, min(last_row, first_row + 6000) + 1):
            for col_idx in columns:
                cell = ws.cell(row_idx, col_idx)
                found = re.match(r"\s*(B[BS])(\d+)", str(cell.value or ""))
                if found:
                    target_sheet = serial_to_row[found.group(1)][0]
                    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{target_sheet}'!A{int(found.group(2)) + 2}", display=str(cell.value))
                    stamp(cell, link_style)

    stages_ws = add_sheet("Matching stages", "Matching stages · lines matched after the engine's own passes",
                          "Stages taken from the BOTS Bank book reco tool, run only on lines the engine left open. Each group adds up exactly; none is confirmed until reviewed. Serials link to the registers.")
    by_stage = extra.get("by_stage") or {}
    stage_summary = []
    for key, (label, rule) in stage_info.items():
        groups_here = [g for g in stage_groups if g.get("stage") == key]
        pairs_here = [m for m in stage_pairs if m.get("stage") == key]
        count = len(groups_here) + len(pairs_here)
        amount = round(sum(abs(float(g.get("right_total") or 0)) for g in groups_here) + sum(abs(float(m.get("right_amount") or 0)) for m in pairs_here), 2)
        review = sum(1 for g in groups_here if g.get("confirmation_required")) + sum(1 for m in pairs_here if m.get("confirmation_required"))
        stage_summary.append([label, rule, count, amount, review, "Review required" if review else ("Confirmed (reference grade)" if count else "Nothing found")])
    table(stages_ws, ["Stage", "Rule", "Matches", "Bank amount", "Needing review", "Status"], stage_summary, 4, "StageSummary")
    for row_idx in range(5, 5 + len(stage_summary)):
        stages_ws.cell(row_idx, 4).number_format = money_fmt
    detail_start = 5 + len(stage_summary) + 2
    stages_ws.cell(detail_start - 1, 1, "Every line matched by these stages").font = Font(bold=True, color=teal, size=12)
    detail_rows = []
    for number, g in enumerate(stage_groups, 1):
        detail_rows.append([f"S{number}", stage_info.get(g["stage"], (g["stage"], ""))[0], f"{g['date_span'][0]} to {g['date_span'][1]}",
                            serial_ids("left", g.get("left_records", [])), g.get("left_total"), serial_ids("right", g.get("right_records", [])), g.get("right_total"),
                            g.get("variance"), g.get("review_status", "REVIEW_REQUIRED"), g.get("review_reason", ""), "; ".join(g.get("evidence") or [])])
    for number, m in enumerate(stage_pairs, len(stage_groups) + 1):
        detail_rows.append([f"S{number}", stage_info.get(m["stage"], (m["stage"], ""))[0], f"{m.get('left_date')} to {m.get('right_date')}",
                            serial_ids("left", [m["left"]]), m.get("left_amount"), serial_ids("right", [m["right"]]), m.get("right_amount"), m.get("variance"),
                            m.get("review_status", "CONFIRMED"), m.get("review_reason") or "Cheque number and amount agree on the same date.", m.get("reference", "")])
    if not detail_rows:
        detail_rows = [["No line was matched by these stages"] + [""] * 10]
    detail_end_row = table(stages_ws, ["Ref", "Stage", "Dates", "Book entries", "Book total", "Bank lines", "Bank total", "Difference", "Review status", "Why it needs review", "Evidence"],
                           detail_rows, detail_start, "StageDetail")
    stages_ws.freeze_panes = None
    for row_idx in range(detail_start + 1, detail_end_row + 1):
        for col_idx in (5, 7, 8): stages_ws.cell(row_idx, col_idx).number_format = money_fmt
    link_cells(stages_ws, detail_start + 1, detail_end_row, (4, 6))
    for col, width in {"A": 34, "B": 44, "C": 24, "D": 22, "E": 16, "F": 22, "G": 16, "H": 14, "I": 18, "J": 60, "K": 48}.items():
        stages_ws.column_dimensions[col].width = width

    items = extra.get("reconciling_items") or {"bank_only": [], "books_only": [], "proof": {}}
    items_ws = add_sheet("Reconciling items", "Reconciling items · every open line, described, and the proof",
                         "Lines with no counterpart after all stages, each described by what it most likely is. Serials link to the registers. The proof shows the difference between the two totals is fully accounted for.")
    def item_rows(side: str, entries: list[dict[str, Any]]) -> list[list[Any]]:
        return [[display_ids[side].get(str(e["source_row"]), str(e["source_row"])), "Bank statement" if side == "right" else "Bank book", e["date"], e["amount"],
                 e["narration"], e["class"], e["explanation"]] for e in entries]
    rows_items = item_rows("right", items["bank_only"]) + item_rows("left", items["books_only"])
    if not rows_items:
        rows_items = [["None: every line was matched"] + [""] * 6]
    items_end = table(items_ws, ["Line", "Source", "Date", "Amount", "Narration / party", "What it most likely is", "What to do"], rows_items, 4, "ReconcilingItems")
    for row_idx in range(5, items_end + 1):
        items_ws.cell(row_idx, 4).number_format = money_fmt
    link_cells(items_ws, 5, items_end, (1,))
    items_ws.freeze_panes = "A5"
    classes = sorted({r[5] for r in rows_items if r[5]})
    class_start = items_end + 3
    items_ws.cell(class_start - 1, 1, "Open lines by kind").font = Font(bold=True, color=teal, size=12)
    class_rows = [[kind, f'=COUNTIF($F$5:$F${items_end},A{class_start + 1 + i})', f'=SUMIF($F$5:$F${items_end},A{class_start + 1 + i},$D$5:$D${items_end})'] for i, kind in enumerate(classes)]
    class_end = table(items_ws, ["Kind", "Lines", "Net amount"], class_rows or [["None", 0, 0]], class_start, "OpenByKind")
    for row_idx in range(class_start + 1, class_end + 1):
        items_ws.cell(row_idx, 3).number_format = money_fmt
    items_ws.freeze_panes = "A5"
    proof = items.get("proof") or {}
    proof_start = class_end + 3
    items_ws.cell(proof_start - 1, 1, "Proof that the difference between the two totals is explained").font = Font(bold=True, color=teal, size=12)
    proof_rows = [
        ["Book entries, net total", proof.get("books_total"), "Every dated book entry, signed in bank-account direction."],
        ["Bank lines, net total", proof.get("bank_total"), "Every dated bank line, signed."],
        ["Difference (books less bank)", f"=B{proof_start + 1}-B{proof_start + 2}", "What has to be explained."],
        ["Add: book entries with no bank line", proof.get("books_open_total"), "Listed above as Bank book."],
        ["Less: bank lines with no book entry", proof.get("bank_open_total"), "Listed above as Bank statement."],
        ["Amount differences inside matched lines and groups", proof.get("matched_differences"), "Sum of the differences of matched pairs and groups (reviewed in Queries and Groups)."],
        ["Explained", f"=B{proof_start + 4}-B{proof_start + 5}+B{proof_start + 6}", "Open book entries less open bank lines plus matched differences."],
        ["Left unexplained", f"=ROUND(B{proof_start + 3}-B{proof_start + 7},2)", "Must be nil; anything else means a line was dropped or counted twice."],
    ]
    proof_end = table(items_ws, ["Proof line", "Amount", "Basis"], proof_rows, proof_start, "ReconciliationProof")
    for row_idx in range(proof_start + 1, proof_end + 1):
        items_ws.cell(row_idx, 2).number_format = money_fmt
    items_ws.cell(proof_end, 1).font = Font(bold=True, color=navy)
    for row_idx in range(proof_start, proof_end + 1):  # the basis text runs across the wide columns instead of wrapping in a narrow one
        items_ws.merge_cells(start_row=row_idx, start_column=3, end_row=row_idx, end_column=7)
    items_ws.freeze_panes = "A5"
    for col, width in {"A": 44, "B": 18, "C": 14, "D": 16, "E": 44, "F": 34, "G": 70}.items():
        items_ws.column_dimensions[col].width = width
    for sheet in (stages_ws, items_ws):
        sheet.merge_cells("A2:H2")
        sheet.row_dimensions[2].height = 32

    # Links from the other schedules to the registers.
    for sheet_name, columns, first in (("Queries", (5, 9), 5), ("Q1", (5, 9), 6), ("Q2", (5, 9), 6), ("Q3", (5, 9), 6), ("Q4", (5, 9), 6), ("Q5", (5, 9), 6), ("Q6", (5, 9), 6),
                                       ("Q7", (5, 9), 6), ("Q8", (5, 9), 6), ("Q9", (5, 9), 6), ("Mapped lines", (2, 3), 5), ("Groups", (4, 7), 5)):
        if sheet_name in wb.sheetnames:
            link_cells(wb[sheet_name], first, wb[sheet_name].max_row, columns)
    summary_link_row = controls_start + len(summary_metrics) + 3
    for offset, (name, note) in enumerate((("Matching stages", "Lines matched by the additional stages, with their review status"), ("Reconciling items", "Every open line described, and the proof"))):
        cell = summary_ws.cell(summary_link_row + offset, 1, name)
        cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{name}'!A1", display=name)
        cell.style = "Hyperlink"
        summary_ws.cell(summary_link_row + offset, 2, note)

    # Keep the workbook concise and navigable like the supplied workpaper.
    wanted_order = ["Read Me", "Summary", "Report", "Report BS vs BB vs PR",
                    "Bank vs Books", "Books vs Bank", "Matching stages", "Reconciling items", "Groups", "Reversals", "Cheque deposits",
                    "Compared as totals", "Things to check", "Queries", "Q1", "Q2", "Q3", "Q4",
                    "Q5", "Q6", "Q7", "Q8", "Q9", "Mapped lines",
                    "Party bank vs books vs master", "Purchase register vs bank", "Vendor Queries",
                    "Vendor master source", "Purchase register source", "Checks we ran", "Verification",
                    "Files used", "Bank statement (combined)", "Bank book (combined)"]
    wb._sheets = [wb[name] for name in wanted_order if name in wb.sheetnames]
    for ws in wb.worksheets:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.sheet_format.defaultRowHeight = 18
    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    wb.calculation.calcMode = "auto"
    wb.save(file_path)
    return {"excel_report": str(file_path), "filename": file_path.name,
            "download_url": f"/api/download?name={file_path.name}", "sheets": wb.sheetnames,
            "template": "bank_book_reconciliation"}
