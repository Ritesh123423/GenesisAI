"""Audit workpaper and Markdown report generation tools."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _slugify_title(title: str, default: str = "audit_report") -> str:
    """Turn a report title into a clean, descriptive filename stem."""
    cleaned = re.sub(r"^(?:genesisai|auditagent)\s*[:·-]?\s*", "", title.strip(), flags=re.IGNORECASE)
    slug = re.sub(r"[^a-z0-9]+", "_", cleaned.lower()).strip("_")
    return (slug[:48].rstrip("_") if slug else default)


def generate_audit_report(
    title: str,
    scope: str,
    findings: list[dict[str, Any]],
    output_dir: str = "./audit_output",
    summary: str = "",
    evidence_files: list[str] | None = None,
) -> dict[str, Any]:
    """Generate a formal Markdown audit report and JSON workpaper.

    Args:
        title: Title of the audit engagement or memo.
        scope: Scope and period covered by the audit.
        findings: List of finding dicts with keys: title, severity, description, evidence, recommendation.
        output_dir: Directory where report files will be saved.
        summary: Executive summary text.
        evidence_files: Optional list of source evidence filenames/paths.

    Returns:
        Paths to the generated Markdown report and JSON workpaper.
    """
    out_path = Path(output_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = _slugify_title(title, default="audit_report")

    md_file = out_path / f"{slug}_{timestamp}.md"
    json_file = out_path / f"{slug}_workpaper_{timestamp}.json"

    severity_counts: dict[str, int] = {}
    for f in findings:
        sev = str(f.get("severity", "Medium")).title()
        severity_counts[sev] = severity_counts.get(sev, 0) + 1

    lines = [
        f"# {title}",
        "",
        f"- **Generated (UTC):** {datetime.now(tz=timezone.utc).isoformat()}",
        f"- **Scope:** {scope}",
        f"- **Total Findings:** {len(findings)}",
        "",
        "## Executive Summary",
        summary or "Automated audit procedures completed across collected evidence.",
        "",
        "## Findings Overview",
        "| Severity | Count |",
        "| --- | ---: |",
    ]
    for sev in ("Critical", "High", "Medium", "Low", "Informational"):
        if sev in severity_counts:
            lines.append(f"| {sev} | {severity_counts[sev]} |")

    lines.extend(["", "## Detailed Audit Findings"])
    if not findings:
        lines.append("No exceptions or material findings were identified.")
    else:
        for idx, f in enumerate(findings, start=1):
            lines.extend([
                f"### {idx}. {f.get('title', 'Untitled Finding')} [{f.get('severity', 'Medium')}]",
                f"**Observation:** {f.get('description', '')}",
                "",
                f"**Evidence:** {f.get('evidence', 'See attached workpaper.')}",
                "",
                f"**Recommendation:** {f.get('recommendation', 'Review and remediate.')}",
                "",
            ])

    if evidence_files:
        lines.extend(["## Evidence Examined", *[f"- `{ef}`" for ef in evidence_files], ""])

    md_file.write_text("\n".join(lines), encoding="utf-8")
    workpaper = {
        "title": title,
        "scope": scope,
        "generated_at_utc": datetime.now(tz=timezone.utc).isoformat(),
        "summary": summary,
        "severity_counts": severity_counts,
        "findings": findings,
        "evidence_files": evidence_files or [],
    }
    json_file.write_text(json.dumps(workpaper, indent=2, default=str), encoding="utf-8")

    return {
        "markdown_report": str(md_file),
        "json_workpaper": str(json_file),
        "total_findings": len(findings),
    }


def _style_header(ws: Any, headers: list[str], row_idx: int = 1, color: str = "1F2937") -> None:
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # type: ignore[import-not-found]

    fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
    font = Font(color="FFFFFF", bold=True, size=10)
    thin = Side(border_style="thin", color="374151")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=row_idx, column=col_idx)
        cell.fill = fill
        cell.font = font
        cell.border = border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = f"A{row_idx + 1}"


def _autofit_columns(ws: Any) -> None:
    from openpyxl.utils import get_column_letter  # type: ignore[import-not-found]

    for col_idx, col in enumerate(ws.columns, start=1):
        max_len = 0
        col_letter = get_column_letter(col_idx)
        for cell in col:
            val = str(cell.value or "")
            if not val.startswith("="):
                max_len = max(max_len, len(val))
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 13), 40)


def generate_excel_workpaper(
    title: str = "GenesisAI Audit & Reconciliation Workpaper",
    reconciliation_result: dict[str, Any] | None = None,
    datasets: dict[str, list[dict[str, Any]]] | None = None,
    findings: list[dict[str, Any]] | None = None,
    output_dir: str = "./audit_output",
) -> dict[str, Any]:
    """Generate a stylish multi-sheet Excel (.xlsx) workpaper by GenesisAI with dynamic columns & live formulas."""
    if reconciliation_result and reconciliation_result.get("report_template") == "bank_book_reconciliation":
        from audit_agent.tools.bank_reporter import generate_bank_book_workpaper
        return generate_bank_book_workpaper(
            title=title, result=reconciliation_result, datasets=datasets, output_dir=output_dir,
        )
    try:
        import openpyxl  # type: ignore[import-not-found]
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # type: ignore[import-not-found]
        from openpyxl.utils import get_column_letter  # type: ignore[import-not-found]
    except ImportError:
        return {"error": "openpyxl is required to generate Excel (.xlsx) files"}

    out_path = Path(output_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = _slugify_title(title, default="audit_workpaper")
    xlsx_file = out_path / f"{slug}_{timestamp}.xlsx"

    wb = openpyxl.Workbook()
    ws_summary = wb.active
    ws_summary.title = "Summary"
    ws_summary.append(["GenesisAI · Automated Audit Workpaper", title])
    ws_summary.append(["Prepared By", "GenesisAI (Local Agentic AI)"])
    ws_summary.append(["Generated (UTC)", datetime.now(tz=timezone.utc).isoformat()])
    ws_summary.append([])
    ws_summary["A1"].font = Font(bold=True, size=14, color="D97757")
    ws_summary["B1"].font = Font(bold=True, size=12)

    thin = Side(border_style="thin", color="D1D5DB")
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")
    green_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    amber_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    red_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    has_rec = reconciliation_result is not None
    if has_rec:
        ws_rec = wb.create_sheet("Reconciliation")
        all_matches = (
            [(m, "Pass 1: Reference") for m in reconciliation_result.get("pass1_reference_matches", [])]
            + [(m, "Pass 2: Date+Amount") for m in reconciliation_result.get("pass2_date_amount_matches", [])]
            + [(m, "Pass 3: Amount Only") for m in reconciliation_result.get("pass3_amount_only_matches", [])]
        )

        # Dynamically discover all columns from left & right records
        left_cols: list[str] = []
        right_cols: list[str] = []
        for m, _ in all_matches:
            for k in (m.get("left") or {}).keys():
                if k not in left_cols:
                    left_cols.append(k)
            for k in (m.get("right") or {}).keys():
                if k not in right_cols:
                    right_cols.append(k)
        if not left_cols:
            left_cols = ["reference", "date", "amount"]
        if not right_cols:
            right_cols = ["reference", "date", "amount"]

        cols_used = reconciliation_result.get("columns_used", {})
        l_amt_name = (cols_used.get("left") or {}).get("amount") or next(
            (c for c in left_cols if any(t in c.lower() for t in ("amount", "debit", "credit", "total", "balance"))),
            left_cols[-1],
        )
        r_amt_name = (cols_used.get("right") or {}).get("amount") or next(
            (c for c in right_cols if any(t in c.lower() for t in ("amount", "debit", "credit", "total", "balance"))),
            right_cols[-1],
        )

        meta_headers = ["Match Pass", "Audit Category"]
        left_headers = [f"Book: {c}" for c in left_cols]
        right_headers = [f"Bank: {c}" for c in right_cols]
        formula_headers = ["Book Signed Amount", "Bank Signed Amount", "Variance (Formula)", "Status (Formula)"]
        all_headers = meta_headers + left_headers + right_headers + formula_headers

        # Row 1: Merged Group Banners
        ws_rec.append([""] * len(all_headers))
        groups = [
            (1, len(meta_headers), "RECONCILIATION CLASSIFICATION", "111827"),
            (len(meta_headers) + 1, len(meta_headers) + len(left_headers), "BOOK / LEFT SOURCE COLUMNS", "1E3A8A"),
            (
                len(meta_headers) + len(left_headers) + 1,
                len(meta_headers) + len(left_headers) + len(right_headers),
                "BANK / RIGHT SOURCE COLUMNS",
                "134E4A",
            ),
            (len(all_headers) - 3, len(all_headers), "GENESISAI SIGNED AMOUNTS & FORMULAS", "7C2D12"),
        ]
        for start_c, end_c, label, hex_col in groups:
            if end_c >= start_c:
                if end_c > start_c:
                    ws_rec.merge_cells(start_row=1, start_column=start_c, end_row=1, end_column=end_c)
                c = ws_rec.cell(row=1, column=start_c, value=label)
                c.fill = PatternFill(start_color=hex_col, end_color=hex_col, fill_type="solid")
                c.font = Font(color="FFFFFF", bold=True, size=10)
                c.alignment = Alignment(horizontal="center", vertical="center")

        # Row 2: Column Headers
        _style_header(ws_rec, all_headers, row_idx=2, color="1F2937")

        l_signed_idx = len(all_headers) - 3
        r_signed_idx = len(all_headers) - 2
        var_col_idx = len(all_headers) - 1
        status_col_idx = len(all_headers)
        l_signed_letter = get_column_letter(l_signed_idx)
        r_signed_letter = get_column_letter(r_signed_idx)
        var_letter = get_column_letter(var_col_idx)
        status_letter = get_column_letter(status_col_idx)

        row_num = 3
        for m, pass_label in all_matches:
            l_row = m.get("left") or {}
            r_row = m.get("right") or {}
            cat = m.get("category") or pass_label
            la_val = m.get("left_amount")
            ra_val = m.get("right_amount")
            row_vals = (
                [pass_label, cat]
                + [l_row.get(c, "") for c in left_cols]
                + [r_row.get(c, "") for c in right_cols]
                + [
                    float(la_val) if la_val is not None else "",
                    float(ra_val) if ra_val is not None else "",
                    f"=IF(OR(ISBLANK({l_signed_letter}{row_num}),ISBLANK({r_signed_letter}{row_num})),\"\",{l_signed_letter}{row_num}-{r_signed_letter}{row_num})",
                    (
                        f'=IF(OR(ISBLANK({l_signed_letter}{row_num}),ISBLANK({r_signed_letter}{row_num})),"DATA_ERROR",'
                        f'IF(ABS({var_letter}{row_num})>0.01,"AMOUNT_MISMATCH",'
                        f'IF(B{row_num}="Reference Matched","MATCHED",'
                        f'IF(B{row_num}="Date Mismatch","DATE_MISMATCH",'
                        f'IF(B{row_num}="Reference Mismatch","REF_MISMATCH",'
                        f'IF(B{row_num}="Amount Only Matched","LOW_CONFIDENCE_CANDIDATE","DATE_AMOUNT_MATCH"))))))'
                    ),
                ]
            )
            ws_rec.append(row_vals)
            for col_i in range(1, len(all_headers) + 1):
                cell = ws_rec.cell(row=row_num, column=col_i)
                cell.border = cell_border
                if row_num % 2 == 0:
                    cell.fill = zebra_fill
            ws_rec.cell(row=row_num, column=l_signed_idx).number_format = "#,##0.00"
            ws_rec.cell(row=row_num, column=r_signed_idx).number_format = "#,##0.00"
            ws_rec.cell(row=row_num, column=var_col_idx).number_format = "#,##0.00"

            status_cell = ws_rec.cell(row=row_num, column=status_col_idx)
            if "Mismatch" in cat:
                status_cell.fill = red_fill if "Amount" in cat else amber_fill
            elif "Amount Only" in cat:
                status_cell.fill = amber_fill
            else:
                status_cell.fill = green_fill
            row_num += 1

        last_data_row = max(3, row_num - 1)
        if row_num > 3:
            total_row = ["TOTAL", f'=COUNTA(A3:A{last_data_row})&" items"'] + [""] * (len(all_headers) - 2)
            total_row[l_signed_idx - 1] = f"=SUM({l_signed_letter}3:{l_signed_letter}{last_data_row})"
            total_row[r_signed_idx - 1] = f"=SUM({r_signed_letter}3:{r_signed_letter}{last_data_row})"
            total_row[var_col_idx - 1] = f"=SUM({var_letter}3:{var_letter}{last_data_row})"
            total_row[status_col_idx - 1] = f'=COUNTIF({status_letter}3:{status_letter}{last_data_row},"MATCHED")&" matched"'
            ws_rec.append(total_row)
            for c in range(1, len(all_headers) + 1):
                tc = ws_rec.cell(row=row_num, column=c)
                tc.font = Font(bold=True)
                tc.border = cell_border
        _autofit_columns(ws_rec)

        # Amount Mismatches exception sheet
        amt_mm = reconciliation_result.get("amount_mismatches", [])
        if amt_mm:
            ws_am = wb.create_sheet("Amount_Mismatches")
            _style_header(
                ws_am,
                ["Reference", "Book Date", "Bank Date", "Book Signed Amount", "Bank Signed Amount", "Variance (Formula)"],
                row_idx=1,
                color="991B1B",
            )
            for idx, m in enumerate(amt_mm, start=2):
                lr, rr = m.get("left") or {}, m.get("right") or {}
                ws_am.append([
                    m.get("reference", ""),
                    lr.get((cols_used.get("left") or {}).get("date") or "posting_date", ""),
                    rr.get((cols_used.get("right") or {}).get("date") or "value_date", ""),
                    m.get("left_amount", 0.0),
                    m.get("right_amount", 0.0),
                    f"=D{idx}-E{idx}",
                ])
            _autofit_columns(ws_am)

        # Unmatched / Not Found sheets
        for sheet_title, rows in (
            ("Not_Found_Book", reconciliation_result.get("unmatched_left", [])),
            ("Not_Found_Bank", reconciliation_result.get("unmatched_right", [])),
        ):
            ws_u = wb.create_sheet(sheet_title)
            if rows:
                cols = list(rows[0].keys())
                _style_header(ws_u, cols, row_idx=1, color="7F1D1D")
                for r in rows:
                    ws_u.append([r.get(c) for c in cols])
            else:
                _style_header(ws_u, ["Status"], row_idx=1, color="14532D")
                ws_u.append(["No unmatched records"])
            _autofit_columns(ws_u)

        grouped = reconciliation_result.get("grouped_matches", [])
        if grouped:
            ws_g = wb.create_sheet("Grouped_Reconciliation")
            _style_header(ws_g, ["Date", "Status", "Book Rows", "Bank Rows", "Book Net Total",
                                 "Bank Net Total", "Variance", "Book Source Rows", "Bank Source Rows",
                                 "Review Note"], row_idx=1, color="155E75")
            for item in grouped:
                ws_g.append([item.get("date"), item.get("category"), item.get("left_count"),
                    item.get("right_count"), item.get("left_total"), item.get("right_total"),
                    item.get("variance"), ", ".join(str(r.get("source_row", "")) for r in item.get("left_records", [])),
                    ", ".join(str(r.get("source_row", "")) for r in item.get("right_records", [])),
                    item.get("review_note") or ("Daily debit and credit totals agree. Individual transaction allocation is not established; review source rows." if item.get("method")=="same-date debit and credit totals" else "The listed rows net to an exact amount under the stated rule. Review source rows and supporting evidence before sign-off.")])
            _autofit_columns(ws_g)

        balance_check = reconciliation_result.get("bank_balance_check", {})
        ws_bc = wb.create_sheet("Balance_Check")
        _style_header(ws_bc, ["Bank Source Row", "Date", "Expected Balance", "Statement Balance",
                              "Variance", "Result"], row_idx=1, color="0F766E")
        for item in balance_check.get("failures", []):
            ws_bc.append([item.get("source_row"), item.get("date"), item.get("expected_balance"),
                          item.get("observed_balance"), item.get("variance"), "REVIEW"])
        if not balance_check.get("failures"):
            ws_bc.append([None, None, None, None, None,
                          f"No running-balance breaks across {balance_check.get('rows_tested', 0)} checked statement rows"])
        _autofit_columns(ws_bc)

        query_rows = reconciliation_result.get("verification_candidates", [])
        ws_q = wb.create_sheet("Queries")
        query_headers = ["Book Row", "Bank Row", "Review Status", "Confidence", "Matched Criteria",
                         "Matching Combinations", "Book Date", "Bank Date", "Book Amount", "Bank Amount",
                         "Variance", "Narration Similarity", "Book Narration", "Bank Narration",
                         "Book Record (JSON)", "Bank Record (JSON)"]
        _style_header(ws_q, query_headers, row_idx=1, color="92400E")
        if query_rows:
            for q in query_rows:
                ws_q.append([
                    q.get("left_row_number"), q.get("right_row_number"), q.get("status"), q.get("confidence"),
                    ", ".join(q.get("criteria", [])), "\n".join(q.get("matching_combinations", [])),
                    q.get("left_date"), q.get("right_date"), q.get("left_amount"), q.get("right_amount"),
                    q.get("amount_variance"), q.get("narration_similarity"), q.get("left_narration"),
                    q.get("right_narration"), json.dumps(q.get("left", {}), default=str),
                    json.dumps(q.get("right", {}), default=str),
                ])
        else:
            ws_q.append(["No multi-signal candidates require review"])
        ws_q.freeze_panes = "A2"
        ws_q.auto_filter.ref = ws_q.dimensions
        _autofit_columns(ws_q)

        # Summary KPIs with live formulas
        _style_header(ws_summary, ["Reconciliation Metric", "Live Formula / Value"], row_idx=5, color="111827")
        has_rows = row_num > 3
        ws_summary.append(["Total Reconciled Rows", f"=COUNTA(Reconciliation!A3:A{last_data_row})" if has_rows else 0])
        ws_summary.append(["Exact Ref+Date+Amount Matches", f'=COUNTIF(Reconciliation!{status_letter}3:{status_letter}{last_data_row},"MATCHED")' if has_rows else 0])
        ws_summary.append(["Date+Amount Matches", f'=COUNTIF(Reconciliation!{status_letter}3:{status_letter}{last_data_row},"DATE_AMOUNT_MATCH")+COUNTIF(Reconciliation!{status_letter}3:{status_letter}{last_data_row},"REF_MISMATCH")' if has_rows else 0])
        ws_summary.append(["Amount-Only Candidates (Review)", '=COUNTIF(Queries!E:E,"amount")'])
        ws_summary.append(["Amount Mismatches (Exceptions)", f'=COUNTIF(Reconciliation!{status_letter}3:{status_letter}{last_data_row},"AMOUNT_MISMATCH")' if has_rows else 0])
        ws_summary.append(["Total Book Signed Amount", f"=SUM(Reconciliation!{l_signed_letter}3:{l_signed_letter}{last_data_row})" if has_rows else 0])
        ws_summary.append(["Total Bank Signed Amount", f"=SUM(Reconciliation!{r_signed_letter}3:{r_signed_letter}{last_data_row})" if has_rows else 0])
        ws_summary.append(["Net Variance", f"=SUM(Reconciliation!{var_letter}3:{var_letter}{last_data_row})" if has_rows else 0])
        ws_summary.append(["Not Found in Bank (Book Only)", "=MAX(0,COUNTA(Not_Found_Book!A2:A10000))"])
        ws_summary.append(["Not Found in Book (Bank Only)", "=IF(Not_Found_Bank!A2=\"No unmatched records\",0,MAX(0,COUNTA(Not_Found_Bank!A2:A10000)))"])
        ws_summary.append(["Multi-Signal Queries for Review", len(query_rows)])
        summary_data = reconciliation_result.get("summary", {})
        for label, key in (
            ("Book transaction population", "total_left"),
            ("Bank statement transaction population", "total_right"),
            ("Book net transaction movement", "left_signed_total"),
            ("Bank net transaction movement", "right_signed_total"),
            ("Book receipts / credits", "left_credit_total"),
            ("Bank deposits / credits", "right_credit_total"),
            ("Book payments / debits", "left_debit_total"),
            ("Bank withdrawals / debits", "right_debit_total"),
            ("Source net movement variance", "signed_total_variance"),
            ("Book opening balance", "left_opening_balance"),
            ("Bank opening balance", "right_opening_balance"),
            ("Opening balance variance", "opening_balance_variance"),
            ("Book closing balance", "left_closing_balance"),
            ("Bank closing balance", "right_closing_balance"),
            ("Closing balance variance", "closing_balance_variance"),
            ("Grouped same-date total groups", "grouped_date_total_matches"),
            ("Book rows covered by grouped totals", "grouped_left_rows"),
            ("Bank rows covered by grouped totals", "grouped_right_rows"),
            ("Reference matched rows with date exceptions", "date_mismatches"),
            ("Reference matched rows with amount exceptions", "amount_mismatches"),
            ("Bank running-balance rows checked", "bank_balance_rows_tested"),
            ("Bank running-balance breaks", "bank_balance_failures"),
            ("Separate account mapping applied", "accounts_partitioned"),
        ):
            ws_summary.append([label, summary_data.get(key)])
        source_metadata = reconciliation_result.get("source_metadata", {})
        for side, title in (("left", "Book"), ("right", "Bank statement")):
            meta = source_metadata.get(side, {})
            ws_summary.append([f"{title} source file", meta.get("file", "")])
            ws_summary.append([f"{title} worksheet selected", meta.get("sheet_name", "")])
            ws_summary.append([f"{title} header row in source", meta.get("header_row", "")])
            ws_summary.append([f"{title} rows parsed", meta.get("row_count", "")])
        parameters = reconciliation_result.get("matching_parameters", {})
        ws_summary.append(["Amount matching tolerance", parameters.get("amount_tolerance")])
        ws_summary.append(["Date matching window (days)", parameters.get("date_window_days")])
        ws_summary.append(["Reference matching window (days)", parameters.get("reference_window_days")])
        ws_summary.append(["Maximum entries in bulk subset check", parameters.get("max_combination_size")])
        ws_summary.append(["Book debit treated as incoming", parameters.get("left_debit_is_incoming")])
        ws_summary["A6"].value = "One-to-one Matched Rows"
        ws_summary["A11"].value = "Matched-row Book Signed Amount"
        ws_summary["A12"].value = "Matched-row Bank Signed Amount"
        ws_summary["A13"].value = "Matched-row Net Variance"

    if findings:
        ws_f = wb.create_sheet("Findings")
        _style_header(ws_f, ["#", "Severity", "Title", "Description", "Recommendation"], row_idx=1, color="1F2937")
        for idx, f in enumerate(findings, start=1):
            ws_f.append([
                idx,
                f.get("severity", "Medium"),
                f.get("title", ""),
                f.get("description", ""),
                f.get("recommendation", ""),
            ])
        _autofit_columns(ws_f)

    if datasets:
        for ds_name, rows in datasets.items():
            safe_name = f"Src_{ds_name}"[:28]
            if safe_name in wb.sheetnames:
                continue
            ws_d = wb.create_sheet(safe_name)
            if rows:
                cols = list(rows[0].keys())
                _style_header(ws_d, cols, row_idx=1, color="374151")
                for r in rows:
                    ws_d.append([r.get(c) for c in cols])
            _autofit_columns(ws_d)

    _autofit_columns(ws_summary)
    wb.save(str(xlsx_file))
    return {
        "excel_report": str(xlsx_file),
        "filename": xlsx_file.name,
        "download_url": f"/api/download?name={xlsx_file.name}",
        "sheets": wb.sheetnames,
    }


def generate_pdf_report(
    title: str,
    lines: list[str],
    output_dir: str = "./audit_output",
) -> dict[str, Any]:
    """Generate a clean, downloadable PDF audit report using pure Python."""
    out_path = Path(output_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = _slugify_title(title, default="audit_report")
    pdf_file = out_path / f"{slug}_{timestamp}.pdf"

    all_lines = [title, f"Generated (UTC): {datetime.now(tz=timezone.utc).isoformat()}", "-" * 60, *lines]
    # Wrap long lines and paginate (max 45 lines per page)
    wrapped: list[str] = []
    for raw in all_lines:
        s = str(raw)
        while len(s) > 85:
            wrapped.append(s[:85])
            s = s[85:]
        wrapped.append(s)

    pages = [wrapped[i : i + 45] for i in range(0, len(wrapped), 45)] or [["Empty Report"]]
    objects: list[bytes] = []

    # 1: Catalog, 2: Pages, 3: Font
    page_ids: list[int] = []
    next_id = 4
    page_objs: list[bytes] = []
    for page_lines in pages:
        content_cmds = ["BT", "/F1 10 Tf", "50 750 Td", "14 TL"]
        for idx, line in enumerate(page_lines):
            esc_line = line.encode("latin-1", errors="replace").decode("latin-1")
            esc_line = esc_line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if idx == 0:
                content_cmds.append(f"({esc_line}) Tj")
            else:
                content_cmds.append(f"T* ({esc_line}) Tj")
        content_cmds.append("ET")
        stream_bytes = "\n".join(content_cmds).encode("latin-1")
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        page_objs.append(
            f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_id} 0 R /Resources << /Font << /F1 3 0 R >> >> >> endobj\n".encode("latin-1")
        )
        page_objs.append(
            f"{content_id} 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream endobj\n"
        )

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objects.append(f"2 0 obj << /Type /Pages /Kids [{kids_str}] /Count {len(page_ids)} >> endobj\n".encode("latin-1"))
    objects.append(b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Courier >> endobj\n")
    objects.extend(page_objs)

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    pdf_file.write_bytes(bytes(out))

    return {
        "pdf_report": str(pdf_file),
        "filename": pdf_file.name,
        "download_url": f"/api/download?name={pdf_file.name}",
        "pages": len(pages),
    }
