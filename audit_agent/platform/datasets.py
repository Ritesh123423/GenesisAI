"""Engagement-scoped data service: the entry point the assistant (and a thin contextual API) uses.

Every method takes the signed-in user, obtains evidence through the evidence
service (which enforces engagement access) and checks that datasets belong to
the engagement. Callers restrict it to the audit team.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from audit_agent.data import anomaly, compare, ingest, planner, quality, relationships, transform
from audit_agent.data.profile import profile_dataset
from audit_agent.data.store import DatasetStore
from audit_agent.tools import formats, workbook

TABULAR = (formats.of("tabular") - {".xlsb"}) | {".txt"}   # a .txt may hold a delimited table; the loader does not open .xlsb
MAX_PAGE = 500


class DataService:
    def __init__(self, evidence: Any, documents: Any, output_dir: str | Path) -> None:
        self.evidence = evidence
        self.documents = documents
        self.store = DatasetStore(Path(output_dir) / "datasets.sqlite3")

    # ------------------------------------------------------------ datasets

    def dataset(self, engagement_id: str, dataset_id: str) -> dict[str, Any]:
        found = self.store.get(dataset_id)
        if not found or found["engagement_id"] != engagement_id:
            raise LookupError("Dataset not found in this engagement.")
        return found

    def for_evidence(self, engagement_id: str, user: dict[str, Any], evidence_ids: list[str]) -> dict[str, Any]:
        """Datasets for the chosen evidence, loading each file once. Reports files that are not tables."""
        datasets: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for evidence_id in evidence_ids:
            item = self.documents._item(engagement_id, evidence_id, user)
            extension = str(item.get("extension") or Path(str(item.get("original_filename") or "")).suffix).lower()
            if extension not in TABULAR:
                skipped.append({"evidence_id": evidence_id, "filename": item["original_filename"], "reason": "not a table format"})
                continue
            outcomes = ingest.register_file(self.store, item=item, path=self.documents._source_path(item), user_id=user["id"])
            for outcome in outcomes:
                if outcome.get("dataset"):
                    datasets.append(outcome["dataset"])
                else:
                    skipped.append({"evidence_id": evidence_id, "filename": item["original_filename"],
                                    "reason": outcome.get("message") or outcome["status"]})
        return {"datasets": [d for d in datasets if d["status"] in {"READY", "PARTIAL"}], "skipped": skipped}

    def profile(self, dataset: dict[str, Any]) -> dict[str, Any]:
        if dataset.get("profile"):
            return dataset["profile"]
        profile, columns = profile_dataset(self.store, dataset)
        self.store.set_profile(dataset["id"], profile, columns)
        return profile

    def public(self, dataset: dict[str, Any]) -> dict[str, Any]:
        meta = dataset.get("meta") or {}
        return {"dataset_id": dataset["id"], "name": dataset["name"], "kind": dataset["kind"], "version": dataset["version"],
                "evidence_id": dataset.get("evidence_id"), "sheet": dataset.get("sheet"), "rows": dataset["row_count"],
                "columns": [{"index": c["index"], "name": c["name"], "type": c.get("type")} for c in dataset["columns"]],
                "status": dataset["status"], "parents": dataset["parent_ids"], "created_at": dataset["created_at"],
                "scope": meta.get("scope"), "warnings": meta.get("warnings", []), "header": meta.get("header")}

    def page(self, engagement_id: str, dataset_id: str, offset: int = 0, limit: int = 100) -> dict[str, Any]:
        dataset = self.dataset(engagement_id, dataset_id)
        limit = max(1, min(limit, MAX_PAGE))
        rows = self.store.page(dataset_id, max(0, offset), limit)
        return {"dataset": self.public(dataset), "offset": offset, "limit": limit, "total": dataset["row_count"],
                "columns": [c["name"] for c in dataset["columns"]], "rows": rows}

    # ------------------------------------------------------------ analysis

    def analyze(self, engagement_id: str, user: dict[str, Any], prompt: str, datasets: list[dict[str, Any]],
                plan_override: dict[str, Any] | None = None, hints: dict[str, Any] | None = None) -> dict[str, Any]:
        """Answer a data question. Returns status completed, needs_clarification or unsupported."""
        try:
            intent = (plan_override or {}).get("intent") or planner.detect_intent(prompt)
            if intent == "combine":
                return self._combine(engagement_id, user, datasets)
            if intent == "unmatched" or (intent is None and len(datasets) == 2 and "match" in prompt.casefold()):
                return self._unmatched(engagement_id, user, datasets, hints)
            dataset = self._choose(prompt, datasets, (hints or {}).get("dataset"))
            profile = self.profile(dataset)
            plan = plan_override or planner.build_plan(prompt, dataset, profile, intent, hints)
            outcome = planner.run(self.store, dataset, plan, profile, engagement_id=engagement_id,
                                  org_id=dataset["org_id"], user_id=user["id"])
            operation_id = self.store.record(
                engagement_id=engagement_id, kind="analysis", inputs=[dataset["id"]],
                outputs=[outcome["derived_dataset_id"]] if outcome["derived_dataset_id"] else [], spec=plan,
                summary={"text": outcome["text"], "checks": outcome["checks"]}, status="COMPLETED",
                warnings=outcome["limitations"], created_by=user["id"])
            return {"status": "completed", "plan": plan, "operation_id": operation_id, **outcome}
        except planner.Clarify as ask:
            return {"status": "needs_clarification", "question": ask.question, "options": ask.options, "field": ask.field}
        except transform.TransformError as exc:
            return {"status": "failed", "error": str(exc)}

    def _choose(self, prompt: str, datasets: list[dict[str, Any]], hint: str | None = None) -> dict[str, Any]:
        if hint:
            named = [d for d in datasets if d["name"].casefold() == str(hint).strip().casefold()]
            if len(named) == 1:
                return named[0]
        if not datasets:
            raise planner.Clarify("There is no table to analyse. Attach a spreadsheet or CSV file.")
        if len(datasets) == 1:
            return datasets[0]
        words = set(planner._words(prompt))
        named = [d for d in datasets if {w for w in planner._words(d["name"]) if len(w) > 3} & words]
        if len(named) == 1:
            return named[0]
        measure_words = [d for d in datasets if self._can_answer(d, prompt)]
        if len(measure_words) == 1:
            return measure_words[0]
        raise planner.Clarify("More than one table is attached. Which should I use?", [d["name"] for d in datasets][:10], "dataset")

    def _can_answer(self, dataset: dict[str, Any], prompt: str) -> bool:
        try:
            planner.build_plan(prompt, dataset, self.profile(dataset))
            return True
        except planner.Clarify:
            return False

    def _combine(self, engagement_id: str, user: dict[str, Any], datasets: list[dict[str, Any]]) -> dict[str, Any]:
        if len(datasets) < 2:
            raise planner.Clarify("Combining needs at least two tables. Attach more files or select the sheets to stack.")
        made = transform.run(self.store, engagement_id=engagement_id, org_id=datasets[0]["org_id"], user_id=user["id"],
                             inputs=datasets, steps=[{"op": "combine", "params": {"add_source_column": True}}],
                             name="Combined data", kind="combine")
        out = made["dataset"]
        missing = [w for w in made["warnings"] if w["code"] == "columns_missing_in_input"]
        return {"status": "completed", "plan": {"intent": "combine"}, "operation_id": made["operation_id"], "derived_dataset_id": out["id"],
                "result": {"kind": "table", "dataset_id": out["id"], "columns": [c["name"] for c in out["columns"]],
                           "rows": [p["values"] for p in self.store.page(out["id"], 0, 50)], "row_count": out["row_count"], "shown": min(50, out["row_count"])},
                "text": f"Combined **{len(datasets)}** tables into **{out['row_count']:,}** rows; a `_source_dataset` column shows where each row came from.",
                "checks": [{"check": "Row count equals the sum of the inputs", "passed": out["row_count"] == sum(d["row_count"] for d in datasets)}],
                "limitations": ["Columns are matched by name (ignoring case); columns missing from a file stay blank."] if missing else [],
                "assumptions": [], "sources": [{"dataset_id": d["id"], "name": d["name"]} for d in datasets]}

    def _unmatched(self, engagement_id: str, user: dict[str, Any], datasets: list[dict[str, Any]],
                   hints: dict[str, Any] | None = None) -> dict[str, Any]:
        if len(datasets) != 2:
            raise planner.Clarify("Matching needs exactly two tables. Which two should I compare?", [d["name"] for d in datasets][:10], "dataset")
        left, right = datasets
        found = relationships.discover(self.store, left, right, self.profile(left), self.profile(right), limit=5)
        cands = found["candidates"]
        chosen = str((hints or {}).get("keys") or "")
        if " = " in chosen:  # the user answered the question: use exactly the pair they named
            left_name, right_name = chosen.split(" = ", 1)
            cands = [c for c in cands if (c["left_column"], c["right_column"]) == (left_name, right_name)]
        elif (not cands or cands[0]["confidence"] == "low"
              or (len(cands) > 1 and cands[0]["score"] - cands[1]["score"] < 0.05 and cands[1]["confidence"] == "high")):
            raise planner.Clarify("I could not choose the matching columns with confidence. Which columns identify the same record?",
                                  [f"{c['left_column']} = {c['right_column']}" for c in cands], "keys")
        if not cands:
            raise planner.Clarify("That pair is not among the candidates. Which columns identify the same record?", [], "keys")
        top = cands[0]
        keys = [{"left": top["left_column"], "right": top["right_column"]}]
        done = compare.compare(self.store, left, right, keys, engagement_id=engagement_id, user_id=user["id"])
        counts = done["counts"]
        sample, _ = self.store.matches(done["comparison_id"], None, 0, 1)
        unmatched_left, _ = self.store.matches(done["comparison_id"], "unmatched_left", 0, 20)
        unmatched_right, _ = self.store.matches(done["comparison_id"], "unmatched_right", 0, 20)
        return {"status": "completed", "plan": {"intent": "unmatched", "keys": keys}, "operation_id": done["comparison_id"], "derived_dataset_id": None,
                "result": {"kind": "comparison", "comparison_id": done["comparison_id"], "counts": counts, "totals": done["totals"],
                           "schema": done["schema"], "differences_by_column": done["differences_by_column"],
                           "unmatched_left": unmatched_left, "unmatched_right": unmatched_right, "keys": keys},
                "text": (f"Compared **{left['name']}** with **{right['name']}** using **{top['left_column']} = {top['right_column']}** "
                         f"(overlap {top['evidence']['value_overlap']:.0%}): {counts.get('exact', 0) + counts.get('normalised', 0):,} matched, "
                         f"{counts.get('unmatched_left', 0):,} only in the first, {counts.get('unmatched_right', 0):,} only in the second, "
                         f"{counts.get('fuzzy_candidate', 0):,} similar-but-unconfirmed, {done['matched_with_differences']:,} matched with different values."),
                "checks": [], "assumptions": [f"Matching columns were chosen from the data (confidence {top['confidence']}): {top['left_column']} = {top['right_column']}."],
                "limitations": ["Fuzzy matches are candidates only and are not counted as matched."],
                "sources": [{"dataset_id": left["id"], "name": left["name"]}, {"dataset_id": right["id"], "name": right["name"]}]}

    # --------------------------------------------------------------- export

    def export(self, engagement_id: str, dataset_id: str, target: Path, file_type: str, with_summary: bool = True) -> dict[str, Any]:
        dataset = self.dataset(engagement_id, dataset_id)
        columns = [c["name"] for c in dataset["columns"]]
        rows = (values for _, values in self.store.iter_rows(dataset_id))
        if file_type == "csv":
            return {"rows": workbook.write_csv(target, columns, rows)}
        sheets = [{"name": "Data", "columns": columns, "rows": rows,
                   "notes": [f"{dataset['name']} - {dataset['row_count']:,} rows. Exported by GenesisAI. Dataset {dataset['id']}, version {dataset['version']}."]}]
        return workbook.write_workbook(target, sheets, dataset["name"])

    # ------------------------------------------------ contextual operations
    # Thin wrappers for the optional "open this result" views and for follow-up actions in chat.

    def list(self, engagement_id: str, kind: str | None = None, offset: int = 0, limit: int = 50) -> dict[str, Any]:
        rows, total = self.store.list(engagement_id, kind or None, max(0, offset), max(1, min(limit, 200)))
        return {"datasets": [self.public(d) for d in rows], "total": total}

    def detail(self, engagement_id: str, dataset_id: str) -> dict[str, Any]:
        dataset = self.dataset(engagement_id, dataset_id)
        return {"dataset": self.public(dataset), "profile": self.profile(dataset), "lineage": dataset.get("lineage") or []}

    def history(self, engagement_id: str, kind: str | None = None, offset: int = 0, limit: int = 50) -> dict[str, Any]:
        rows, total = self.store.operations(engagement_id, kind or None, max(0, offset), max(1, min(limit, 200)))
        return {"operations": [{"operation_id": r["id"], "kind": r["kind"], "inputs": r["inputs"], "outputs": r["outputs"],
                                "status": r["status"], "summary": r["summary"], "warnings": r["warnings"],
                                "created_at": r["created_at"], "duration_ms": r.get("duration_ms")} for r in rows], "total": total}

    def propose_cleaning(self, engagement_id: str, user: dict[str, Any], dataset_id: str) -> dict[str, Any]:
        dataset = self.dataset(engagement_id, dataset_id)
        profile = self.profile(dataset)
        plan = quality.propose(self.store, dataset, profile, quality.detect(self.store, dataset, profile))
        return {"proposal_id": self.store.save_proposal(dataset_id, engagement_id, plan, user["id"]), **plan}

    def apply_cleaning(self, engagement_id: str, user: dict[str, Any], proposal_id: str, approvals: list[dict[str, Any]],
                       name: str | None = None) -> dict[str, Any]:
        proposal = self.store.proposal(proposal_id)
        if not proposal or proposal["engagement_id"] != engagement_id:
            raise LookupError("Cleaning proposal not found in this engagement.")
        if proposal["status"] != "PROPOSED":
            raise transform.TransformError("This proposal has already been applied.")
        dataset = self.dataset(engagement_id, proposal["dataset_id"])
        done = quality.apply(self.store, proposal["plan"], dataset, approvals, engagement_id=engagement_id,
                             org_id=dataset["org_id"], user_id=user["id"], name=name)
        self.store.mark_proposal(proposal_id, "APPLIED" if done.get("dataset") else "NO_CHANGE", done.get("operation_id"))
        return {"dataset": self.public(done["dataset"]) if done.get("dataset") else None, "applied": done["applied"],
                "operation_id": done.get("operation_id"), "summary": done.get("summary"), "note": done.get("note"),
                "original_dataset_id": dataset["id"], "original_unchanged": True}

    def apply_safe_cleaning(self, engagement_id: str, user: dict[str, Any], proposal_id: str) -> dict[str, Any]:
        """Approve only the steps that need no decision (for example trimming spaces)."""
        proposal = self.store.proposal(proposal_id)
        if not proposal or proposal["engagement_id"] != engagement_id:
            raise LookupError("Cleaning proposal not found in this engagement.")
        safe = [{"id": i["id"]} for i in proposal["plan"]["items"] if i["step"] and not i["options"] and i["confidence"] == "high"]
        return self.apply_cleaning(engagement_id, user, proposal_id, safe)

    def run_transform(self, engagement_id: str, user: dict[str, Any], dataset_ids: list[str], steps: list[dict[str, Any]],
                      name: str | None = None, preview: bool = False) -> dict[str, Any]:
        inputs = [self.dataset(engagement_id, d) for d in dataset_ids]
        if not inputs:
            raise transform.TransformError("Give at least one dataset.")
        if preview:
            return {"preview": transform.preview(self.store, inputs, steps)}
        made = transform.run(self.store, engagement_id=engagement_id, org_id=inputs[0]["org_id"], user_id=user["id"],
                             inputs=inputs, steps=steps, name=name)
        return {"dataset": self.public(made["dataset"]), "operation_id": made["operation_id"], "summary": made["summary"],
                "warnings": made["warnings"]}

    def discover(self, engagement_id: str, left_id: str, right_id: str) -> dict[str, Any]:
        left, right = self.dataset(engagement_id, left_id), self.dataset(engagement_id, right_id)
        return relationships.discover(self.store, left, right, self.profile(left), self.profile(right))

    def join(self, engagement_id: str, user: dict[str, Any], left_id: str, right_id: str, on: Any, how: str = "inner",
             execute: bool = False, confirm_expansion: bool = False, name: str | None = None) -> dict[str, Any]:
        left, right = self.dataset(engagement_id, left_id), self.dataset(engagement_id, right_id)
        if not execute:
            return {"preview": relationships.preview(self.store, left, right, on, how)}
        made = relationships.execute(self.store, left, right, on, how, engagement_id=engagement_id, org_id=left["org_id"],
                                     user_id=user["id"], name=name, confirm_expansion=confirm_expansion)
        return {"dataset": self.public(made["dataset"]), "operation_id": made["operation_id"], **made["preview"]}

    def compare_datasets(self, engagement_id: str, user: dict[str, Any], left_id: str, right_id: str, keys: Any,
                         fuzzy: bool = True, tolerance: str = "0") -> dict[str, Any]:
        left, right = self.dataset(engagement_id, left_id), self.dataset(engagement_id, right_id)
        return compare.compare(self.store, left, right, keys, engagement_id=engagement_id, user_id=user["id"],
                               tolerance=str(tolerance), fuzzy=bool(fuzzy))

    def comparison_matches(self, engagement_id: str, comparison_id: str, category: str | None, offset: int, limit: int) -> dict[str, Any]:
        operation = self.store.operation(comparison_id)
        if not operation or operation["engagement_id"] != engagement_id or operation["kind"] != "comparison":
            raise LookupError("Comparison not found in this engagement.")
        rows, total = self.store.matches(comparison_id, category or None, max(0, offset), max(1, min(limit, 200)))
        return {"comparison_id": comparison_id, "summary": operation["summary"], "matches": rows, "total": total}

    def anomalies(self, engagement_id: str, dataset_id: str, **options: Any) -> dict[str, Any]:
        dataset = self.dataset(engagement_id, dataset_id)
        try:
            return anomaly.detect(self.store, dataset, self.profile(dataset), **options)
        except ValueError as exc:
            raise transform.TransformError(str(exc)) from exc
