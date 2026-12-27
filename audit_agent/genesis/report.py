"""The chat reply for a run of the agent team: status, what each agent did, the main movements, what the
independent reviewer found, and what is left for the auditor. Every figure comes from the agents' results."""

from __future__ import annotations

from typing import Any

STATUS_WORDS = {
    "verified": "Verified — the independent reviewer re-performed the work and found no problem.",
    "requires_review": "Requires review — the work is done, and the reviewer lists what a person must look at.",
    "completed": "Completed — not yet independently verified.",
    "partially_completed": "Partially completed — the figures were re-performed without error, but some work could "
                           "not be finished (see Open below).",
    "blocked": "Blocked — the work could not be done (see below).",
}


def _fmt(x: Any) -> str:
    return "—" if x is None else f"{x:,.2f}"


def _distinct(row: dict, rows: list[dict]) -> str:
    """The part of a line's section that tells it from another line with the same label ("Current liabilities")."""
    others = [set(x["section"].split(" › ")) for x in rows if x["label"] == row["label"] and x is not row]
    parts = row["section"].split(" › ")
    return next((p for p in parts if all(p not in o for o in others)), parts[-1])


def team_reply(outcome: Any, attached: bool) -> str:
    results = {r["agent"]: r for r in outcome.results.values()}
    lines = ["**Financial statement analysis**" + (" — the working paper is attached below." if attached else ""),
             "", f"**Status:** {STATUS_WORDS.get(outcome.status, outcome.status)}", "", "**What the team did**"]
    names = {"financial_statements": "Financial statement agent", "variance": "Variance agent",
             "financial_data": "Data agent", "standards": "Standards agent", "investigation": "Investigation agent",
             "workpaper": "Workpaper agent", "quality_review": "Quality reviewer"}
    for agent, r in results.items():
        lines.append(f"- {names.get(agent, agent)} ({r['status'].replace('_', ' ')}): {r['summary']}")
    variance = results.get("variance")
    if variance:
        for table in variance["output"].get("tables", []):
            rows = sorted([r for r in table["rows"] if r["significant"]], key=lambda r: -abs(r["change"]))[:8]
            twice = {r["label"] for r in table["rows"] if sum(x["label"] == r["label"] for x in table["rows"]) > 1}
            if rows:
                lines += ["", f"**Significant movements — {table['statement'].strip()}** ({table['current']} v {table['previous']}, "
                              f"{table['unit'] or 'units as in the file'})"]
                for r in rows:
                    pct = "new" if r["pct"] is None else f"{r['pct']:+.1f}%"
                    name = r["label"] + (f" ({_distinct(r, table['rows'])})" if r["label"] in twice and r["section"] else "")
                    lines.append(f"- {name}: {_fmt(r['previous'])} → {_fmt(r['current'])} ({_fmt(r['change'])}, {pct})")
    investigation = results.get("investigation")
    if investigation:
        cases = investigation["output"].get("cases", [])
        explained = [c for c in cases if c["drivers"].get("found")][:6]
        if explained:
            lines += ["", "**What drives them (from the notes)**"]
            for c in explained:
                top = "; ".join(f"{i['label'][:50]} {_fmt(i['change'])}" for i in c["drivers"]["items"][:3])
                lines.append(f"- {c['line']}: {top}")
        open_cases = [c["line"] for c in cases if not c["drivers"].get("found")]
        if open_cases:
            lines.append(f"- No breakdown that adds up was found in the notes for: {', '.join(open_cases[:10])}.")
    fs = results.get("financial_statements")
    if fs:
        fw = fs["output"].get("framework") or {}
        if fw.get("note"):
            lines += ["", f"**Framework:** {fw['note']}"]
        gaps = [f for f in fs["findings"] if f["kind"] in ("missing_information", "exception")]
        if gaps:
            lines += ["", "**Exceptions and missing information**"] + [f"- {f['title']}: {f['detail']}" for f in gaps[:8]]
    review = results.get("quality_review")
    if review and review["output"].get("problems"):
        lines += ["", "**Errors the quality reviewer found**"] + [f"- {p}" for p in review["output"]["problems"][:8]]
    elif review and review["output"].get("checks"):
        lines += ["", f"**Quality review:** {sum(review['output']['checks'].values())} checks re-performed from your "
                      "original files; no error found."]
    if review and review["output"].get("open"):
        lines += ["", "**Open — not finished**"] + [f"- {p}" for p in review["output"]["open"][:8]]
    if outcome.narrative:
        lines += ["", f"**Explanation** (written by the local model {outcome.narrative_by_model}; its figures were checked)",
                  outcome.narrative]
    lines += ["", "Analytical procedures point to where to look; explanations, judgements and conclusions are yours."]
    return "\n".join(lines)


def template_reply(outcome: Any, attached: bool) -> str:
    results = {r["agent"]: r for r in outcome.results.values()}
    made = results.get("template_workpaper")
    review = results.get("quality_review")
    if not made:
        return outcome.summary
    t = made["output"]["template"]
    lines = [f"**This year's working in the format of {t['template']}**" + (" — attached below." if attached else ""),
             "", f"**Status:** {STATUS_WORDS.get(outcome.status, outcome.status)}", "",
             f"- Period moved from {t['old_year']} to {t['new_year']}; layout, formats and {t['formulas_after']} formulas kept.",
             f"- {len(t['filled'])} figures filled from this year's data, each with its source in the Roll-forward notes sheet."]
    if t["carried"]:
        lines.append(f"- {len(t['carried'])} previous-year figures taken from last year's working (this year's data does "
                     "not show that year).")
    if t["inserted"]:
        lines.append("- New this year, rows added: " + ", ".join(x["label"] for x in t["inserted"][:10]) + ".")
    if t["refreshed"]:
        lines += [f"- {x['sheet']} refilled with this year's {x['from']} ({x['rows']} rows)." for x in t["refreshed"]]
    if t["not_in_data"]:
        lines.append("- In last year's working but not in this year's data (kept, no figure): " +
                     ", ".join(x["label"] for x in t["not_in_data"][:10]) + ".")
    if t["missing"]:
        lines.append(f"- **{len(t['missing'])} figure(s) have no source this year and were left blank** (shaded): " +
                     "; ".join(f"{x['cell']} {x['label']}" for x in t["missing"][:8]) + ".")
    if t["differs"]:
        lines.append("- Last year's figures that differ in this year's data (restated?): " + "; ".join(
            f"{x['label']} {x['last_year_working']:,.2f} → {x['this_year_data']:,.2f}" for x in t["differs"][:6]) + ".")
    if t["judgements"]:
        lines.append(f"- {len(t['judgements'])} conclusion(s), remark(s) or sign-off(s) were not carried forward: they are "
                     "marked for this year, with last year's words in a comment.")
    if review:
        if review["output"].get("problems"):
            lines += ["", "**Errors the quality reviewer found**"] + [f"- {p}" for p in review["output"]["problems"][:8]]
        else:
            lines += ["", f"**Quality review:** {sum(review['output'].get('checks', {}).values())} checks re-performed "
                          "(figures against your files, formulas kept, totals against your client's totals); no error found."]
    for note in t["notes"][:4]:
        lines.append(f"- Note: {note}")
    return "\n".join(lines)
