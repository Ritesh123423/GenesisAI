"""Build a report from results that already exist. Numbers and rows are copied from the engines' stored output.

Nothing here calculates; it arranges what was produced, the evidence it came from and the review caveats.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from audit_agent.output import model as m

ROW_LIMIT_IN_REPORT = 200  # rows kept in the model for a result table; Excel streams the full table from the dataset


def _plain(text: str) -> str:
    return re.sub(r"[*`]", "", text or "")


def evidence_section(service: Any, prepared: Any, datasets: list[dict[str, Any]], operations: list[str]) -> dict[str, Any]:
    rows = []
    for evidence_id in prepared.turn_evidence_ids:
        try:
            item = service.platform.evidence.get_evidence(evidence_id, prepared.user) or {}
        except Exception:
            item = {}
        loaded = [d for d in datasets if d.get("evidence_id") == evidence_id]
        rows.append([evidence_id, item.get("original_filename") or next((r["filename"] for r in prepared.inventory if r["id"] == evidence_id), ""),
                     item.get("sha256") or "not recorded", item.get("version") or "", ", ".join(f"{d.get('sheet') or d['name']}: {d['row_count']:,} rows" for d in loaded)])
    blocks = [m.table(["Evidence ID", "File", "SHA-256", "Version", "Loaded as"], rows, "Evidence used")]
    if datasets:
        blocks.append(m.table(["Dataset ID", "Name", "Sheet", "Rows", "Status", "Header confidence"],
                              [[d["id"], d["name"], d.get("sheet") or "", d["row_count"], d["status"],
                                ((d.get("meta") or {}).get("header") or {}).get("confidence", "")] for d in datasets], "Datasets"))
    if operations:
        blocks.append(m.paragraph("Operation IDs (stored with the data): " + ", ".join(dict.fromkeys(o for o in operations if o))))
    blocks.append(m.paragraph("Row references in this report are source rows (sheet and row number in the original file)."))
    return m.section("Evidence and lineage", *blocks)


def _result_blocks(result: dict[str, Any], outcome: dict[str, Any]) -> list[dict[str, Any] | None]:
    kind = result.get("kind")
    blocks: list[dict[str, Any] | None] = []
    if kind == "scalar":
        rows = [[result["label"], result["value"]], ["Rows used", result.get("rows_used", "")]]
        if "min" in result:
            rows += [["Smallest", result["min"]], ["Largest", result["max"]]]
        blocks.append(m.keyvalue(rows))
    elif kind == "table":
        shown = result["rows"][:ROW_LIMIT_IN_REPORT]
        blocks.append(m.table(result["columns"], shown, "Result", total_rows=result.get("row_count", len(shown)),
                              dataset_id=result.get("dataset_id")))
    elif kind == "findings":
        if "flags" in result:
            blocks.append(m.table(["Class", "Method", "Column", "Count", "Detail", "Example rows"],
                                  [[f["class"], f["method"], f.get("column") or "", f["count"], f["detail"],
                                    ", ".join(map(str, f.get("rows", [])[:10]))] for f in result["flags"]], "Findings"))
            blocks.append(m.caveat(result.get("policy", "")))
        else:
            dup = result.get("duplicate_rows")
            blocks.append(m.paragraph(f"{dup['count']:,} rows repeat exactly; for example rows {', '.join(map(str, dup['rows'][:10]))}." if dup else "No rows repeat exactly."))
            blocks.append(m.table(["Column", "Distinct values", "Rows"], [[r["column"], r["distinct"], r["rows"]] for r in result.get("repeated_identifiers", [])], "Identifier columns with repeats") if result.get("repeated_identifiers") else None)
    elif kind == "comparison":
        blocks.append(m.keyvalue([[k.replace("_", " "), v] for k, v in result["counts"].items()]))
        if result.get("totals"):
            blocks.append(m.table(["Column", "First file total", "Second file total", "Difference"],
                                  [[t["column"], t["left_total"], t["right_total"], t["difference"]] for t in result["totals"]], "Totals compared"))
        for side, label in (("unmatched_left", "Only in the first file"), ("unmatched_right", "Only in the second file")):
            rows = [[r.get("left_row") if side == "unmatched_left" else r.get("right_row"), ", ".join(map(str, (r.get("fields") or {}).get("key", [])))]
                    for r in result.get(side, [])]
            if rows:
                blocks.append(m.table(["Source row", "Key"], rows, label, note="First 20 shown." if len(rows) >= 20 else ""))
        schema = result.get("schema") or {}
        blocks.append(m.bullets([f"Only in the first file: {', '.join(schema.get('only_in_left', []))}" if schema.get("only_in_left") else "",
                                 f"Only in the second file: {', '.join(schema.get('only_in_right', []))}" if schema.get("only_in_right") else ""]))
    elif kind == "cleaning_proposal":
        blocks.append(m.table(["Id", "Step", "Column", "Cells or rows", "Confidence", "Reason", "Choices"],
                              [[i["id"], i["title"], i["column"] or "", i["affected_count"], i["confidence"], i["reason"],
                                ", ".join(o["choice"] for o in i["options"]) or "approve to apply"] for i in result["items"]], "Proposed cleaning (nothing has been changed)"))
        blocks.append(m.caveat(result["policy"]))
    elif kind == "summary":
        blocks.append(m.table(["Column", "Type", "Missing", "Distinct", "Roles"],
                              [[c["name"], c["type"], c["missing"], c["distinct"], ", ".join(c["roles"])] for c in result["columns"]], "Columns"))
        blocks.append(m.paragraph(f"Data quality score {result['quality']['score']}/100. {result['quality']['formula']}"))
    return blocks


def outcome_section(outcome: dict[str, Any], heading: str = "Result") -> dict[str, Any]:
    blocks: list[dict[str, Any] | None] = [m.paragraph(_plain(outcome["text"]))]
    blocks += _result_blocks(outcome["result"], outcome)
    if outcome.get("checks"):
        blocks.append(m.table(["Check", "Outcome"], [[c["check"], "Passed" if c["passed"] else "FAILED"] for c in outcome["checks"]], "Result checks"))
    return m.section(heading, *blocks)


def limitations_section(assumptions: list[str], limitations: list[str], recon: bool) -> dict[str, Any]:
    blocks: list[dict[str, Any] | None] = [m.bullets([f"Assumption: {a}" for a in assumptions] + [f"Limitation: {x}" for x in limitations])]
    blocks.append(m.caveat(m.GENERAL_CAUTION))
    if recon:
        blocks.append(m.caveat(m.RECON_CAUTION))
    return m.section("Assumptions, limitations and review caveats", *blocks)


def recon_sections(out: dict[str, Any]) -> list[dict[str, Any]]:
    data, summary = out["engine_data"], out["summary"]
    counts = [["Confirmed matches", out["matched"]], ["Book items not found in the bank", summary.get("unmatched_left", 0)],
              ["Bank items not found in the book", summary.get("unmatched_right", 0)], ["Review candidates (not confirmed)", data["review_candidate_count"]],
              ["Amount mismatches", summary.get("amount_mismatches", 0)], ["Date mismatches", summary.get("date_mismatches", 0)],
              ["Reference mismatches", len(data.get("reference_mismatches") or [])]]
    control = [[label, "not available" if summary.get(key) is None else summary.get(key)] for label, key in (
        ("Book signed total", "left_signed_total"), ("Bank signed total", "right_signed_total"), ("Variance", "signed_total_variance"),
        ("Opening balance variance", "opening_balance_variance"), ("Closing balance variance", "closing_balance_variance"),
        ("Bank balance failures", "bank_balance_failures"))]

    def side(rows: list[dict[str, Any]], label: str) -> list[list[Any]]:
        return [[label, r.get("source_row", ""), r.get("date", ""), r.get("reference", ""),
                 r.get("amount", r.get("positive_amount", r.get("negative_amount", ""))), r.get("narration", "")] for r in rows]
    exceptions = side(data["unmatched_left"], "In the book, not found in the bank") + side(data["unmatched_right"], "In the bank, not found in the book")
    listing = (m.tagged(m.table(["Side", "Source row", "Date", "Reference", "Amount", "Narration"], exceptions, "Unmatched items",
                                note="Only the first 100 per side are listed; the reconciliation workpaper has the full list." if data.get("unmatched_truncated") else ""), "matrix")
               if exceptions else m.paragraph("No unmatched items."))
    return [
        m.section("Reconciliation results", m.paragraph(f"Bank book: {out['book']['row']['filename']}. Bank statement: {out['statement']['row']['filename']}. Execution {out['execution_id']}."),
                  m.keyvalue(counts), m.keyvalue(control)),
        m.section("Unmatched items", listing),
    ]


def steps_section(steps: list[dict[str, Any]]) -> dict[str, Any]:
    names = {"completed": "Done", "partial": "Partly done", "needs_input": "Needs an answer", "unsupported": "Not available",
             "failed": "Failed", "skipped": "Not run", "pending": "Waiting"}
    return m.section("Steps and outcomes", m.table(["Step", "What", "Outcome", "Detail"],
                     [[s["index"], s["title"], names.get(s["status"], s["status"]), _plain(s.get("summary") or s.get("error") or
                       ((s.get("needs_input") or {}).get("question")) or "")] for s in steps]))


def exceptions_section(lines: list[str]) -> dict[str, Any] | None:
    return m.section("Exceptions and differences", m.bullets([_plain(x).lstrip("- ").strip() for x in lines])) if lines else None


def finish(report: dict[str, Any], sections: list[dict[str, Any] | None]) -> dict[str, Any]:
    report["sections"] = [s for s in sections if s]
    return report


def title_for(kind: str, detail: str = "") -> str:
    return f"{kind}: {detail}"[:140] if detail else kind


def stem(name: str) -> str:
    return Path(str(name)).stem


# ------------------------------------------------------------------ whole reports

def _new(service: Any, prepared: Any, title: str, task: str) -> dict[str, Any]:
    engagement = service.platform.db.get_engagement(prepared.engagement_id) or {}
    user = prepared.user
    return m.new_report(title, task, engagement.get("name") or prepared.engagement_id,
                        user.get("full_name") or user.get("email") or "", list(prepared.turn_evidence_ids))


def _loaded(service: Any, ids: list[str]) -> list[dict[str, Any]]:
    out = []
    for dataset_id in dict.fromkeys(ids):
        found = service.platform.datasets.store.get(dataset_id)
        if found and found["kind"] == "source":
            out.append(found)
    return out


def outcome_report(service: Any, prepared: Any, prompt: str, outcome: dict[str, Any], datasets: list[dict[str, Any]]) -> dict[str, Any]:
    source_name = next((s.get("name") for s in outcome.get("sources", []) if s.get("name")), "")
    report = _new(service, prepared, title_for("Data analysis", source_name), prompt)
    used = [d for d in datasets if d["id"] in {s.get("dataset_id") for s in outcome.get("sources", [])}] or datasets
    return finish(report, [
        m.section("Summary", m.paragraph(_plain(outcome["text"]))),
        outcome_section(outcome, "Result"),
        limitations_section(outcome.get("assumptions", []), outcome.get("limitations", []), False),
        evidence_section(service, prepared, used, [outcome.get("operation_id") or ""]),
    ])


def dataset_report(service: Any, prepared: Any, prompt: str, dataset: dict[str, Any], profile: dict[str, Any], issues: dict[str, Any],
                   proposal: dict[str, Any] | None) -> dict[str, Any]:
    info = profile["dataset"]
    report = _new(service, prepared, title_for("Data workpaper", dataset["name"]), prompt)
    scope = (dataset.get("meta") or {}).get("scope") or {}
    summary = [["Dataset", dataset["name"]], ["Rows", profile["rows"]], ["Columns", len(profile["columns"])], ["Duplicate rows", info["duplicate_rows"]],
               ["Quality score", f"{info['quality']['score']}/100"], ["Score formula", info["quality"]["formula"]],
               ["Candidate keys", "; ".join(" + ".join(k["columns"]) for k in info["candidate_keys"]) or "none found"],
               ["Rows loaded", "all rows of the sheet" if scope.get("complete", True) else f"partial: {scope.get('rows_loaded', 0):,} rows"]]
    sections = [
        m.section("Summary", m.keyvalue(summary)),
        m.section("Columns", m.table(["Column", "Type", "Roles", "Missing", "Missing %", "Distinct", "Flags"],
                  [[c["name"], c["inferred_type"], ", ".join(r["role"] for r in c["roles"]), c["missing"], c["missing_pct"], c["distinct"], ", ".join(c["flags"])]
                   for c in profile["columns"]], "Column profile")),
        m.section("Quality issues (detection only; nothing was changed)",
                  m.table(["Issue", "Severity", "Column", "Count", "Detail", "Rows"],
                          [[i["code"], i["severity"], i["column"] or "", i["count"], i["detail"] or i["title"], ", ".join(map(str, i["rows"][:10]))] for i in issues["issues"]], "Issues found")),
    ]
    if proposal:
        sections.append(m.section("Proposed cleaning (needs approval)", m.table(
            ["Id", "Step", "Column", "Count", "Confidence", "Reason", "Choices"],
            [[i["id"], i["title"], i["column"] or "", i["affected_count"], i["confidence"], i["reason"], ", ".join(o["choice"] for o in i["options"]) or "approve to apply"]
             for i in proposal["items"]]), m.caveat(proposal["policy"])))
    store = service.platform.datasets.store
    sample = [p["values"] for p in store.page(dataset["id"], 0, 50)]
    sections.append(m.section("Data as loaded", m.table([c["name"] for c in dataset["columns"]], sample, "Original data", total_rows=dataset["row_count"],
                              dataset_id=dataset["id"], note="The original file is unchanged.")))
    sections += [limitations_section([], [w.get("message", "") for w in (dataset.get("meta") or {}).get("warnings", [])], False),
                 evidence_section(service, prepared, [dataset] if dataset["kind"] == "source" else _loaded(service, dataset.get("parent_ids") or []), [])]
    return finish(report, sections)


def recon_report(service: Any, prepared: Any, prompt: str, out: dict[str, Any], explanation: list[str] | None = None,
                 steps: list[dict[str, Any]] | None = None, others: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A report of a bank/book reconciliation (and of any other step results in the same task). Reads the stored result only."""
    title = title_for("Bank and book reconciliation", f"{stem(out['book']['row']['filename'])} vs {stem(out['statement']['row']['filename'])}")
    report = _new(service, prepared, title, prompt)
    sections: list[dict[str, Any] | None] = [m.section("Summary", m.paragraph(f"Bank/book reconciliation by the existing deterministic engine. {out['matched']} confirmed matches; "
                                                                           f"{out['summary'].get('unmatched_left', 0)} book items and {out['summary'].get('unmatched_right', 0)} bank items unmatched."))]
    if steps:
        sections.append(steps_section(steps))
    sections += recon_sections(out)
    sections.append(exceptions_section(explanation or []))
    for number, other in enumerate(others or [], 1):
        sections.append(outcome_section(other, f"Additional result {number}"))
    sections.append(limitations_section([], [], True))
    sections.append(evidence_section(service, prepared, _loaded(service, [d for o in (others or []) for s in o.get("sources", []) for d in [s.get("dataset_id")] if d]),
                                     [out["execution_id"]]))
    return finish(report, sections)


def task_report(service: Any, prepared: Any, prompt: str, steps: list[dict[str, Any]], results: dict[str, Any], overall: str) -> dict[str, Any]:
    """The report of an orchestrated task: step outcomes first, then each result that was produced."""
    recon = results.get("reconcile")
    compare = results.get("compare")
    analyses = results.get("analyze") or []
    explanation = (results.get("explain") or {}).get("lines") or []
    title = title_for("Task report", stem(recon["book"]["row"]["filename"]) + " and " + stem(recon["statement"]["row"]["filename"]) if recon else "")
    report = _new(service, prepared, title or "Task report", prompt)
    sections: list[dict[str, Any] | None] = [
        m.section("Summary", m.paragraph(f"Overall outcome: {overall.replace('_', ' ').lower()}. "
                                         f"{sum(s['status'] == 'completed' for s in steps)} of {len(steps)} steps completed. "
                                         "Each step below says what it produced or why it did not.")),
        steps_section(steps)]
    if recon:
        sections += recon_sections(recon)
    if compare:
        sections.append(outcome_section(compare, "Comparison of the two files"))
    sections.append(exceptions_section(explanation))
    for number, outcome in enumerate(analyses, 1):
        sections.append(outcome_section(outcome, f"Analysis {number}"))
    assumptions = [a for o in [compare, *analyses] if o for a in o.get("assumptions", [])]
    limitations = [x for o in [compare, *analyses] if o for x in o.get("limitations", [])]
    sections.append(limitations_section(assumptions, limitations, bool(recon)))
    ids = [s.get("dataset_id") for o in [compare, *analyses] if o for s in o.get("sources", []) if s.get("dataset_id")]
    ops = [o.get("operation_id") for o in [compare, *analyses] if o] + ([recon["execution_id"]] if recon else [])
    sections.append(evidence_section(service, prepared, _loaded(service, ids), ops))
    return finish(report, sections)


# ----------------------------------------------------------- document summaries

STATUS_WORDS = {"found": "Found", "needs_review": "Needs review", "not_found": "Not found",
                "not_found_in_reviewed": "Not found in the passages reviewed"}


def _where(citation: dict[str, Any]) -> str:
    parts = []
    if citation.get("page"):
        parts.append(f"page {citation['page']}")
    if citation.get("section"):
        parts.append(f"section {citation['section']}")
    if citation.get("paragraph"):
        parts.append(f"paragraph {citation['paragraph']}")
    if citation.get("sheet"):
        parts.append(f"sheet {citation['sheet']}" + (f" row {citation['row']}" if citation.get("row") else ""))
    return ", ".join(parts) or "location not recorded"


def clause_sections(payloads: dict[str, dict[str, Any]], names: dict[str, str], prompt: str,
                    lessons: dict[str, Any] | None = None, applied: set[int] | None = None) -> list[dict[str, Any]]:
    """The full clause-by-clause register of each agreement, then the tables the document itself contains."""
    from audit_agent.agent import task_router
    from audit_agent.tools import clause_register

    sections: list[dict[str, Any]] = []
    for number, (evidence_id, payload) in enumerate(payloads.items(), 1):
        result = clause_register.register(payload, task_router.split_prompt(prompt)[0], lessons)
        if not result["rows"]:
            continue
        filename = names.get(evidence_id, evidence_id)
        suffix = f" {number}" if len(payloads) > 1 else ""
        notes = ["Wording is copied from the document; categories, amounts and dates are picked out by pattern."]
        if result["blank_columns"]:
            notes.append(f"Left blank for the reviewer: {', '.join(result['blank_columns'])}.")
        if result["removed"]:
            notes.append(f"{len(result['removed'])} page header/footer line(s) were left out.")
        if result["applied"]:
            notes.append(f"Saved lessons applied: {', '.join(f'#{i}' for i in result['applied'])}.")
            if applied is not None:
                applied.update(result["applied"])
        block = m.table(result["columns"], result["rows"], f"Clause register{suffix}", note=" ".join(notes))
        block["widths"], block["full"] = result["widths"], True
        schedules = [{**m.table(t["columns"], t["rows"], f"Schedule {i}{suffix}"), "full": True}
                     for i, t in enumerate(result["schedules"], 1)]
        blocks = [block] + schedules
        sections.append(m.section(f"Clause by clause: {filename}", *blocks))
    return sections


def loan_sections(payloads: dict[str, dict[str, Any]], names: dict[str, str]) -> list[dict[str, Any]]:
    """For loan agreements: points to review, key terms, arithmetic checks and interest recalculated from the document."""
    from audit_agent.tools import loan_review

    sections: list[dict[str, Any]] = []
    for number, (evidence_id, payload) in enumerate(payloads.items(), 1):
        if not loan_review.is_loan(payload):
            continue
        result = loan_review.review(payload)
        suffix = f" {number}" if len(payloads) > 1 else ""

        def full(columns: list[str], rows: list[list[Any]], caption: str, widths: list[int], note: str = "") -> dict[str, Any]:
            return {**m.table(columns, rows, caption + suffix, note=note), "widths": widths, "full": True}

        blocks = [full(loan_review.POINT_COLUMNS, result["points"] or [["", "", "No points raised by the rules.", "", ""]],
                       "Review points", [6, 15, 48, 16, 15], "Rule-based checks for a reviewer to confirm; not legal advice."),
                  full(loan_review.CHECK_COLUMNS, result["checks"], "Arithmetic checks", [40, 22, 24, 14]),
                  full(loan_review.TERM_COLUMNS, result["terms"], "Key terms", [42, 30, 28])]
        if result["interest"]:
            total = ["Total", "", "", "", "", result["interest_total"], "", ""]
            blocks.append(full(loan_review.INTEREST_COLUMNS, result["interest"] + [total], "Interest recalculated",
                               [6, 15, 15, 7, 15, 13, 13, 13], loan_review.INTEREST_NOTE))
        sections.append(m.section(f"Loan review: {names.get(evidence_id, evidence_id)}", *blocks))
    return sections


def document_report(service: Any, prepared: Any, prompt: str, items: list[dict[str, Any]], coverage: dict[str, Any],
                    omitted: list[dict[str, Any]], style_hint: str | None = None,
                    payloads: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """A summary of what the document engine found: quotations with their locations, status and coverage, nothing added."""
    from audit_agent.tools.clause_candidates import clause_value

    names = {row["evidence_id"]: row["filename"] for row in coverage["documents"]}
    kinds = {r["evidence_id"] for r in coverage["documents"]}
    contract = any(i["key"] in {"parties", "effective_date", "duration", "fee", "payment_terms", "termination", "dispute_resolution"} for i in items)
    label = "Agreement summary" if contract else "Document summary"
    report = _new(service, prepared, title_for(label, ", ".join(stem(names[k]) for k in list(kinds)[:3])), prompt)
    narrative: list[dict[str, Any]] = []
    matrix: list[list[Any]] = []
    attention: list[list[Any]] = []
    by_doc: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_doc.setdefault(item["evidence_id"], []).append(item)
    for evidence_id, rows in by_doc.items():
        filename = names.get(evidence_id, evidence_id)
        paragraphs: list[dict[str, Any] | None] = []
        for item in rows:
            cite = (item.get("citations") or [{}])[0]
            quote = clean_quote = (cite.get("quote") or "").strip()
            where = _where(cite) if cite else ""
            status = item["status"]
            candidate = clause_value(item["key"], quote) if quote and item["key"] != "finding" else None
            candidate_text = " & ".join(candidate) if isinstance(candidate, list) else (candidate or "")
            if status == "found":
                text = f"{item['label']}. {item.get('value') or clean_quote} ({filename}, {where})."
            elif status == "needs_review":
                text = f"{item['label']}. Needs review: {item.get('value') or 'no wording could be verified'} ({filename}, {where}). {item.get('reason') or ''}".strip()
            else:
                text = (f"{item['label']}. {STATUS_WORDS.get(status, status)}. This means the wording search did not locate it; "
                        "it does not mean the document is silent.")
            paragraphs.append(m.tagged(m.paragraph(text), "narrative"))
            matrix.append([filename, item["label"], STATUS_WORDS.get(status, status), candidate_text, quote or item.get("value") or "", where, evidence_id])
            if status != "found":
                attention.append([filename, item["label"], STATUS_WORDS.get(status, status), item.get("reason") or "Not verified against a quotation."])
        narrative.append(m.section(f"Summary of {filename}", *paragraphs))
    for entry in omitted:
        attention.append([entry["filename"], "Whole document", "Not reviewed", entry.get("detail") or entry.get("reason_code") or ""])
    partial = [c for c in coverage["documents"] if c["status"] != "included_full"]
    cov_rows = [[c["filename"], c["status"].replace("_", " "), c.get("passages_included", ""), c.get("passages_total", ""),
                 ", ".join(map(str, c.get("pages_reviewed") or [])), (c.get("detail") or str(c.get("reason_code") or "")).replace("_", " ")] for c in coverage["documents"]]
    intro = ("Every statement below is taken from the document and shown with its source location. Items marked "
             "'Needs review' or 'Not found' have not been verified. Nothing is inferred beyond the quoted wording.")
    limits = [f"{c['filename']}: only {c.get('passages_included', '?')} of {c.get('passages_total', '?')} passages were reviewed (relevant passages only)."
              for c in partial if c["status"] == "included_partial"]
    limits += [f"{e['filename']} was not reviewed: {e.get('detail') or e.get('reason_code')}." for e in omitted]
    lessons = service.lessons.applied_to_tables(str(prepared.user.get("org_id") or ""), prepared.engagement_id)
    applied: set[int] = set()
    register = clause_sections(payloads or {}, names, prompt, lessons, applied) if contract else []
    prepared.lessons_applied = sorted(applied)
    register = (loan_sections(payloads or {}, names) if contract else []) + register
    sections: list[dict[str, Any] | None] = [m.section("Basis of this summary", m.paragraph(intro))] + register + narrative + [
        m.section("Clause matrix", m.tagged(m.table(["Document", "Item", "Status", "Extracted value (candidate)", "Source text", "Location", "Evidence ID"], matrix,
                                                    "Clause matrix"), "matrix")),
        m.section("Findings needing attention", m.tagged(m.table(
            ["Document", "Item", "Status", "Why"],
            attention or [["", "", "No findings", "Every requested item was found with a quotation."]], "Items not verified or not reviewed"), "findings")),
        m.section("Coverage", m.table(["Document", "Coverage", "Passages reviewed", "Passages total", "Pages reviewed", "Note"], cov_rows, "What was read")),
        limitations_section([], limits + ["Extracted values are candidates found by wording and are shown beside the source text they came from."], False),
        evidence_section(service, prepared, [], [])]
    return finish(report, sections)
