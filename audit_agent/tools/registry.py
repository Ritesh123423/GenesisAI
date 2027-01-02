"""Tool registry and JSON-schema definitions for the Audit AI Agent."""

from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from audit_agent.tools.analyzer import (
    audit_sample,
    custom_reconcile,
    detect_anomalies,
    detect_duplicates,
    multi_pass_reconcile,
    profile_dataset,
    reconcile_datasets,
)
from audit_agent.tools.cleaner import clean_dataset
from audit_agent.tools.collector import collect_evidence
from audit_agent.tools.parser import parse_tabular_file, parse_unstructured_text
from audit_agent.tools.pdf_reader import read_document, read_pdf
from audit_agent.tools.document_classifier import classify_document
from audit_agent.tools.reporter import (
    generate_audit_report,
    generate_excel_workpaper,
    generate_pdf_report,
)


def _bounded_range(*args: int) -> range:
    """Bound model-controlled ranges to keep simple analysis loops predictable."""
    result = range(*args)
    if len(result) > 20000:
        raise ValueError("Analysis range is limited to 20,000 iterations")
    return result


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., dict[str, Any]]
    requires_confirmation: bool = False


class AuditToolRegistry:
    """Holds audit tools, in-memory dataset cache, and executes tool calls safely."""

    def __init__(
        self,
        workspace_dir: str | Path = "./sample_audit_data",
        output_dir: str | Path = "./audit_output",
    ) -> None:
        self.workspace_dir = Path(workspace_dir).expanduser().resolve()
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.datasets: dict[str, list[dict[str, Any]]] = {}
        self.dataset_metadata: dict[str, dict[str, Any]] = {}
        self.file_aliases: dict[str, str] = {}
        self.last_reconciliation: dict[str, Any] | None = None
        self._tools: dict[str, ToolSpec] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        specs = [
            ToolSpec(
                name="collect_evidence",
                description="Scan a directory to collect and catalog audit evidence files (PDF, CSV, Excel, JSON, logs) with SHA-256 hashes.",
                parameters={
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "description": "Directory path to scan."},
                        "recursive": {"type": "boolean", "description": "Whether to scan subdirectories."},
                    },
                    "required": ["directory"],
                },
                func=self._collect_evidence,
            ),
            ToolSpec(
                name="read_pdf",
                description="Read a PDF or a scanned image (png/jpg/tiff) via OCR and return its text, tables, and audit fields, PLUS an automatic document-type identification (bank statement, rent or other agreement, invoice, payslip, trial balance, etc.) with a confidence score, and an overall read-confidence. Use document_type to route the file.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the PDF file."},
                    },
                    "required": ["path"],
                },
                func=self._read_pdf_resolved,
            ),
            ToolSpec(
                name="classify_document",
                description="Identify what kind of document some text or a PDF is (bank statement, rent or other agreement, invoice, payslip, GST/tax document, financial statement, trial balance, receipt, insurance policy, utility bill, and more) with a confidence score and the exact jargon that matched. Pass either `text` or a PDF `path`.",
                parameters={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Document text to classify."},
                        "path": {"type": "string", "description": "Path to a PDF to read and classify."},
                    },
                },
                func=self._classify_document_resolved,
            ),
            ToolSpec(
                name="parse_tabular_file",
                description="Parse CSV, TSV, JSON, JSONL, or Excel (.xlsx) into records and store under a dataset_name for cleaning/analysis.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Filename in workspace or full path to tabular file."},
                        "dataset_name": {"type": "string", "description": "Name to store this dataset under in working memory."},
                    },
                    "required": ["path"],
                },
                func=self._parse_and_store,
            ),
            ToolSpec(
                name="parse_unstructured_text",
                description="Extract structured key_value pairs, line_items, or log_entries from raw text.",
                parameters={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Raw text to parse."},
                        "pattern_type": {"type": "string", "enum": ["key_value", "line_items", "log_entries"]},
                    },
                    "required": ["text", "pattern_type"],
                },
                func=parse_unstructured_text,
            ),
            ToolSpec(
                name="clean_dataset",
                description="Clean and normalize a loaded dataset (snake_case columns, ISO dates, currency to float, deduplicate) and return a data quality report.",
                parameters={
                    "type": "object",
                    "properties": {
                        "dataset_name": {"type": "string", "description": "Name of loaded dataset."},
                        "deduplicate": {"type": "boolean", "description": "Remove exact duplicate rows."},
                    },
                    "required": ["dataset_name"],
                },
                func=self._clean_stored,
            ),
            ToolSpec(
                name="profile_dataset",
                description="Profile a loaded dataset with row counts, null counts, min/max/sum/mean/median, and top categories.",
                parameters={
                    "type": "object",
                    "properties": {
                        "dataset_name": {"type": "string", "description": "Name of loaded dataset."},
                    },
                    "required": ["dataset_name"],
                },
                func=self._profile_stored,
            ),
            ToolSpec(
                name="detect_duplicates",
                description="Find duplicate records in a dataset by key fields (e.g. ['invoice_id'] or ['vendor', 'amount']).",
                parameters={
                    "type": "object",
                    "properties": {
                        "dataset_name": {"type": "string", "description": "Name of loaded dataset."},
                        "key_fields": {"type": "array", "items": {"type": "string"}, "description": "Columns to check for duplicates."},
                    },
                    "required": ["dataset_name", "key_fields"],
                },
                func=self._detect_duplicates_stored,
            ),
            ToolSpec(
                name="detect_anomalies",
                description="Run outlier (Z-score), round-dollar, negative-amount, weekend posting, and Benford's Law tests on a dataset.",
                parameters={
                    "type": "object",
                    "properties": {
                        "dataset_name": {"type": "string", "description": "Name of loaded dataset."},
                        "amount_field": {"type": "string", "description": "Numeric amount column name."},
                        "date_field": {"type": "string", "description": "Date column name."},
                    },
                    "required": ["dataset_name"],
                },
                func=self._detect_anomalies_stored,
            ),
            ToolSpec(
                name="reconcile_datasets",
                description="Perform 2-way reconciliation between two datasets or filenames (e.g. general_ledger vs bank_statement).",
                parameters={
                    "type": "object",
                    "properties": {
                        "left_dataset": {"type": "string"},
                        "right_dataset": {"type": "string"},
                        "left_key": {"type": "string"},
                        "right_key": {"type": "string"},
                        "left_amount_field": {"type": "string"},
                        "right_amount_field": {"type": "string"},
                    },
                    "required": ["left_dataset", "right_dataset", "left_key", "right_key"],
                },
                func=self._reconcile_stored,
            ),
            ToolSpec(
                name="custom_reconcile",
                description="Run any custom rule-based reconciliation between two datasets (e.g. PO vs Invoice, Tax vs GL) with custom keys and tolerances, and export Excel.",
                parameters={
                    "type": "object",
                    "properties": {
                        "left_dataset": {"type": "string"},
                        "right_dataset": {"type": "string"},
                        "rules": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "left_keys": {"type": "array", "items": {"type": "string"}},
                                    "right_keys": {"type": "array", "items": {"type": "string"}},
                                    "amount_tolerance": {"type": "number"},
                                },
                            },
                        },
                    },
                    "required": ["left_dataset", "right_dataset", "rules"],
                },
                func=self._custom_reconcile_stored,
            ),
            ToolSpec(
                name="run_python_analysis",
                description="Execute safe Python data analysis on loaded `datasets` (dict of list[dict]) and store output in `result`.",
                parameters={
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "description": "Python code reading `datasets` and assigning `result`."},
                    },
                    "required": ["code"],
                },
                func=self._run_python_analysis,
            ),
            ToolSpec(
                name="multi_pass_reconcile",
                description="Perform deterministic bank-vs-book reconciliation using unique references from columns or narration, date+amount matches (unconfirmed pairs remain explicit queries), uniquely supported amount-only candidates, and bulk subsets up to 28 entries. Preserve ambiguity as review items and export the bank-book workpaper template.",
                parameters={
                    "type": "object",
                    "properties": {
                        "left_dataset": {"type": "string", "description": "Dataset name or filename (e.g. sample_bank_book.xlsx)."},
                        "right_dataset": {"type": "string", "description": "Dataset name or filename (e.g. sample_bank_statement.xlsx)."},
                        "left_ref_field": {"type": "string"},
                        "right_ref_field": {"type": "string"},
                        "left_date_field": {"type": "string"},
                        "right_date_field": {"type": "string"},
                        "left_amount_field": {"type": "string"},
                        "right_amount_field": {"type": "string"},
                        "date_window_days": {"type": "integer", "description": "Maximum posting-date gap for date-plus-amount matches (default 5 days)."},
                        "max_combination_size": {"type": "integer", "description": "Maximum number of entries checked in a unique exact bulk subset (default 28, capped at 28)."},
                        "reference_window_days": {"type": "integer", "description": "Maximum date gap for a unique reference match (default 90 days)."},
                        "left_debit_is_incoming": {"type": "boolean", "description": "For ledger-style bank books with Dr/Cr columns, whether a debit is money received (default true). Transaction-type fields take precedence."},
                        "left_debit_field": {"type": "string"}, "left_credit_field": {"type": "string"},
                        "right_debit_field": {"type": "string"}, "right_credit_field": {"type": "string"},
                        "left_narration_field": {"type": "string"}, "right_narration_field": {"type": "string"},
                        "tolerance": {"type": "number", "description": "Maximum amount difference treated as equal."},
                        "allow_grouped_date_totals": {"type": "boolean"},
                        "case_insensitive_ref": {"type": "boolean"},
                        "allow_unconfirmed_date_amount": {"type": "boolean", "description": "Allow a unique date+amount pair without reference/narration corroboration, but retain it as a review query."},
                        "vendor_master_dataset": {"type": "string", "description": "Optional vendor/supplier master used for code, name, and bank-account checks."},
                        "purchase_register_dataset": {"type": "string", "description": "Optional purchase register used for supplier payments versus net purchases checks."},
                        "client_name": {"type": "string", "description": "Optional client/entity name printed on the Excel and PowerPoint reports."},
                    },
                    "required": ["left_dataset", "right_dataset"],
                },
                func=self._multi_pass_reconcile_stored,
            ),
            ToolSpec(
                name="audit_sample",
                description="Draw a random or monetary-unit statistical audit sample from a loaded dataset.",
                parameters={
                    "type": "object",
                    "properties": {
                        "dataset_name": {"type": "string"},
                        "method": {"type": "string", "enum": ["monetary_unit", "random"]},
                        "sample_size": {"type": "integer"},
                    },
                    "required": ["dataset_name"],
                },
                func=self._sample_stored,
            ),
            ToolSpec(
                name="generate_audit_report",
                description="Write a formal Markdown audit report and JSON workpaper to disk.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "scope": {"type": "string"},
                        "summary": {"type": "string"},
                        "findings": {"type": "array", "items": {"type": "object"}},
                        "output_dir": {"type": "string"},
                    },
                    "required": ["title", "scope", "findings"],
                },
                func=generate_audit_report,
            ),
            ToolSpec(
                name="generate_excel_workpaper",
                description="Generate a multi-sheet Excel (.xlsx) audit & reconciliation report with live Excel formulas (=SUM, =COUNTIF, =IF, variance) and return a download_url.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Report title."},
                        "findings": {"type": "array", "items": {"type": "object"}, "description": "Optional findings list."},
                    },
                    "required": ["title"],
                },
                func=self._generate_excel_stored,
            ),
            ToolSpec(
                name="generate_pdf_report",
                description="Generate a downloadable PDF audit report and return a download_url.",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "PDF report title."},
                        "lines": {"type": "array", "items": {"type": "string"}, "description": "Body lines of the report."},
                    },
                    "required": ["title", "lines"],
                },
                func=self._generate_pdf_stored,
            ),
        ]
        for spec in specs:
            self._tools[spec.name] = spec

    def _resolve_path(self, path_str: str) -> str:
        """Resolve only workspace files or explicit, server-created evidence aliases."""
        if path_str in self.file_aliases:
            alias_path = Path(self.file_aliases[path_str]).expanduser().resolve()
            if alias_path.is_file():
                return str(alias_path)
            raise FileNotFoundError(f"Evidence file is no longer available: {path_str}")
        root = self.workspace_dir.resolve()

        def within_workspace(candidate: Path) -> bool:
            try:
                candidate.resolve().relative_to(root)
                return candidate.resolve().is_file()
            except (OSError, ValueError):
                return False

        raw = Path(path_str).expanduser()
        if raw.exists() and within_workspace(raw):
            return str(raw.resolve())
        ws_candidate = root / path_str
        if within_workspace(ws_candidate):
            return str(ws_candidate.resolve())
        norm_target = Path(path_str).name.strip().lower().replace(" ", "_")
        if root.exists():
            for p in root.rglob("*"):
                if p.is_file() and p.name.lower().replace(" ", "_") == norm_target and within_workspace(p):
                    return str(p.resolve())
        raise ValueError(f"File must be inside the configured workspace or explicitly attached: {path_str}")

    def _collect_evidence(self, directory: str, **kwargs: Any) -> dict[str, Any]:
        """Keep model-directed evidence scans within the configured workspace."""
        root = self.workspace_dir.resolve()
        candidate = Path(directory).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = candidate.resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            raise ValueError("Evidence scans are restricted to the configured workspace")
        if not candidate.is_dir():
            raise ValueError(f"Evidence directory not found: {directory}")
        return collect_evidence(str(candidate), **kwargs)

    def _read_pdf_resolved(self, path: str, **kwargs: Any) -> dict[str, Any]:
        # read_document routes a PDF to read_pdf and an image to OCR, so the
        # same tool handles a scanned photo of a document.
        return read_document(self._resolve_path(path), **kwargs)

    def _classify_document_resolved(self, text: str | None = None, path: str | None = None,
                                    **kwargs: Any) -> dict[str, Any]:
        """Identify a document type from supplied text, or by reading a PDF first."""
        if not text and path:
            read = read_document(self._resolve_path(path))
            text = read.get("full_text", "")
            result = read.get("classification") or classify_document(text)
            result["source_file"] = read.get("file")
            result["extraction_confidence"] = read.get("extraction_confidence", {}).get("score")
            return result
        return classify_document(text or "")

    def _get_dataset(self, dataset_name: str) -> list[dict[str, Any]]:
        if dataset_name in self.datasets:
            return self.datasets[dataset_name]
        # Auto-load if user/LLM passed a filename or stem from workspace_dir
        resolved = Path(self._resolve_path(dataset_name))
        if resolved.exists() and resolved.is_file():
            parsed = self._parse_and_store(str(resolved), dataset_name=resolved.stem)
            if "error" not in parsed:
                cleaned = self._clean_stored(resolved.stem)
                return self.datasets[cleaned["cleaned_dataset_name"]]
        raise KeyError(f"Dataset '{dataset_name}' not loaded. Available: {list(self.datasets.keys())}")

    def _parse_and_store(self, path: str, dataset_name: str | None = None, **kwargs: Any) -> dict[str, Any]:
        resolved_path = self._resolve_path(path)
        res = parse_tabular_file(resolved_path, **kwargs)
        if "error" not in res:
            name = dataset_name or Path(resolved_path).stem
            self.datasets[name] = res["records"]
            self.dataset_metadata[name] = {k:res.get(k) for k in ("file","format","sheet_name","header_row","row_count","not_read") if res.get(k) is not None}
            # Return preview to keep LLM context compact
            return {
                "dataset_name": name,
                "file": res["file"],
                "format": res["format"],
                "columns": res["columns"],
                "row_count": res["row_count"],
                "sample_rows": res["records"][:5],
            }
        return res

    def _clean_stored(self, dataset_name: str, deduplicate: bool = True) -> dict[str, Any]:
        records = self._get_dataset(dataset_name)
        res = clean_dataset(records, deduplicate=deduplicate)
        cleaned_name = dataset_name if dataset_name.endswith("_clean") else f"{dataset_name}_clean"
        self.datasets[cleaned_name] = res["cleaned_records"]
        # Also update the original name so small models referencing either name get cleaned data
        self.datasets[dataset_name] = res["cleaned_records"]
        return {
            "cleaned_dataset_name": cleaned_name,
            "quality_report": res["quality_report"],
            "sample_rows": res["cleaned_records"][:5],
        }

    def _resolve_column(self, records: list[dict[str, Any]], candidate: str | None, keywords: tuple[str, ...]) -> str | None:
        if not records:
            return candidate
        cols = list(records[0].keys())
        if candidate and candidate in cols:
            return candidate
        if candidate:
            lower_map = {c.lower(): c for c in cols}
            if candidate.lower() in lower_map:
                return lower_map[candidate.lower()]
        return next((c for c in cols if any(kw in c.lower() for kw in keywords)), candidate)

    def _profile_stored(self, dataset_name: str) -> dict[str, Any]:
        return profile_dataset(self._get_dataset(dataset_name))

    def _detect_duplicates_stored(self, dataset_name: str, key_fields: list[str]) -> dict[str, Any]:
        records = self._get_dataset(dataset_name)
        resolved = [self._resolve_column(records, k, (k.lower(),)) or k for k in key_fields]
        return detect_duplicates(records, key_fields=resolved)

    def _detect_anomalies_stored(
        self,
        dataset_name: str,
        amount_field: str = "amount",
        date_field: str | None = "date",
    ) -> dict[str, Any]:
        records = self._get_dataset(dataset_name)
        amt_col = self._resolve_column(records, amount_field, ("amount", "total", "debit", "balance", "price", "cost")) or amount_field
        dt_col = self._resolve_column(records, date_field, ("date",))
        return detect_anomalies(records, amount_field=amt_col, date_field=dt_col)

    def _reconcile_stored(
        self,
        left_dataset: str,
        right_dataset: str,
        left_key: str,
        right_key: str,
        left_amount_field: str = "amount",
        right_amount_field: str = "amount",
    ) -> dict[str, Any]:
        left_recs = self._get_dataset(left_dataset)
        right_recs = self._get_dataset(right_dataset)
        lk = self._resolve_column(left_recs, left_key, ("ref", "invoice", "id")) or left_key
        rk = self._resolve_column(right_recs, right_key, ("ref", "invoice", "id")) or right_key
        la = self._resolve_column(left_recs, left_amount_field, ("amount", "debit", "credit", "total", "balance")) or left_amount_field
        ra = self._resolve_column(right_recs, right_amount_field, ("amount", "debit", "credit", "total", "balance")) or right_amount_field
        return reconcile_datasets(
            left_recs,
            right_recs,
            left_key=lk,
            right_key=rk,
            left_amount_field=la,
            right_amount_field=ra,
        )

    def _multi_pass_reconcile_stored(
        self,
        left_dataset: str,
        right_dataset: str,
        left_ref_field: str | None = None,
        right_ref_field: str | None = None,
        left_date_field: str | None = None,
        right_date_field: str | None = None,
        left_amount_field: str | None = None,
        right_amount_field: str | None = None,
        date_window_days: int = 5,
        max_combination_size: int = 28,
        reference_window_days: int = 90,
        left_debit_is_incoming: bool = True,
        left_debit_field: str | None = None,
        left_credit_field: str | None = None,
        right_debit_field: str | None = None,
        right_credit_field: str | None = None,
        left_narration_field: str | None = None,
        right_narration_field: str | None = None,
        tolerance: float = 0.01,
        allow_grouped_date_totals: bool = True,
        case_insensitive_ref: bool = True,
        allow_unconfirmed_date_amount: bool = True,
        additional_stages: bool = True,
        export_excel: bool = True,
        vendor_master_dataset: str | None = None,
        purchase_register_dataset: str | None = None,
        client_name: str | None = None,
        **extra_kwargs: Any,
    ) -> dict[str, Any]:
        # Accept common aliases like left_key / right_key from smaller models
        l_ref = left_ref_field or extra_kwargs.get("left_key")
        r_ref = right_ref_field or extra_kwargs.get("right_key")
        res = multi_pass_reconcile(
            self._get_dataset(left_dataset),
            self._get_dataset(right_dataset),
            left_ref_field=l_ref,
            right_ref_field=r_ref,
            left_date_field=left_date_field,
            right_date_field=right_date_field,
            left_amount_field=left_amount_field,
            right_amount_field=right_amount_field,
            date_window_days=date_window_days,
            max_combination_size=max_combination_size,
            reference_window_days=reference_window_days,
            left_debit_is_incoming=left_debit_is_incoming,
            left_debit_field=left_debit_field,
            left_credit_field=left_credit_field,
            right_debit_field=right_debit_field,
            right_credit_field=right_credit_field,
            left_narration_field=left_narration_field,
            right_narration_field=right_narration_field,
            tolerance=tolerance,
            allow_grouped_date_totals=allow_grouped_date_totals,
            case_insensitive_ref=case_insensitive_ref,
            allow_unconfirmed_date_amount=allow_unconfirmed_date_amount,
            expose_views=additional_stages,
        )
        if additional_stages:
            from audit_agent.tools import bank_stages
            bank_stages.apply(res)  # extra stages on the lines left open; the engine's own matches are untouched
        res["source_metadata"] = {
            "left": {**self.dataset_metadata.get(left_dataset, self.dataset_metadata.get(Path(left_dataset).stem, {"file":left_dataset})), "dataset_name":left_dataset},
            "right": {**self.dataset_metadata.get(right_dataset, self.dataset_metadata.get(Path(right_dataset).stem, {"file":right_dataset})), "dataset_name":right_dataset},
        }
        support_datasets: dict[str, list[dict[str, Any]]] = {}
        for role, dataset_name in (("vendor_master", vendor_master_dataset), ("purchase_register", purchase_register_dataset)):
            if not dataset_name:
                continue
            support_datasets[role] = self._get_dataset(dataset_name)
            res["source_metadata"][role] = {
                **self.dataset_metadata.get(dataset_name, self.dataset_metadata.get(Path(dataset_name).stem, {"file": dataset_name})),
                "dataset_name": dataset_name,
            }
        if support_datasets:
            from audit_agent.tools.party_reconciliation import analyze_vendor_purchase_sources
            res["supporting_analysis"] = analyze_vendor_purchase_sources(
                book_rows=self._get_dataset(left_dataset),
                bank_rows=self._get_dataset(right_dataset),
                vendor_master_rows=support_datasets.get("vendor_master"),
                purchase_register_rows=support_datasets.get("purchase_register"),
                result=res,
            )
        if client_name:
            res["client_name"] = str(client_name).strip()
        res["report_template"] = "bank_book_reconciliation"
        self.last_reconciliation = res
        if export_excel:
            left_label = Path(left_dataset).stem
            right_label = Path(right_dataset).stem
            report_title = f"{str(client_name).strip()} — Bank and Book Reconciliation" if client_name else f"Reconciliation: {left_label} vs {right_label}"
            excel_info = generate_excel_workpaper(
                title=report_title,
                reconciliation_result=res,
                datasets=self.datasets,
                output_dir=str(self.output_dir),
            )
            res["excel_workpaper"] = excel_info
            try:
                from audit_agent.tools.ppt_reporter import generate_reconciliation_pptx
                res["powerpoint_report"] = generate_reconciliation_pptx(
                    title=report_title, client_name=client_name or "", result=res,
                    output_dir=str(self.output_dir),
                )
            except Exception as exc:  # Keep the Excel report if a local PPT dependency fails.
                res["powerpoint_report"] = {"error": f"PowerPoint report could not be generated: {exc}"}
        return res

    def _custom_reconcile_stored(
        self,
        left_dataset: str,
        right_dataset: str,
        rules: list[dict[str, Any]],
        left_amount_field: str | None = None,
        right_amount_field: str | None = None,
        export_excel: bool = True,
    ) -> dict[str, Any]:
        res = custom_reconcile(
            self._get_dataset(left_dataset),
            self._get_dataset(right_dataset),
            rules=rules,
            left_amount_field=left_amount_field,
            right_amount_field=right_amount_field,
        )
        self.last_reconciliation = res
        if export_excel:
            res["excel_workpaper"] = generate_excel_workpaper(
                title=f"GenesisAI Custom Reconciliation: {left_dataset} vs {right_dataset}",
                reconciliation_result=res,
                datasets=self.datasets,
                output_dir=str(self.output_dir),
            )
        return res

    def _run_python_analysis(self, code: str) -> dict[str, Any]:
        """Evaluate a restricted data-analysis subset without Python object execution hooks."""
        import ast
        import collections
        import datetime
        import math
        import re
        import statistics

        if not isinstance(code, str) or len(code) > 30000:
            raise ValueError("Analysis code must be text no longer than 30,000 characters")

        safe_builtins = {
            "len": len, "sum": sum, "min": min, "max": max, "abs": abs, "round": round,
            "sorted": sorted, "enumerate": enumerate, "zip": zip, "range": _bounded_range,
            "list": list, "dict": dict, "set": set, "tuple": tuple, "str": str,
            "int": int, "float": float, "bool": bool, "any": any, "all": all,
        }
        module_attrs = {
            "math": {name for name in dir(math) if not name.startswith("_")},
            "statistics": {name for name in dir(statistics) if not name.startswith("_")},
            "collections": {"Counter", "defaultdict"},
            "datetime": {"date", "datetime", "timedelta"},
            "re": {"compile", "search", "match", "fullmatch", "sub", "findall", "IGNORECASE"},
        }
        safe_methods = {"get", "items", "keys", "values", "lower", "upper", "strip", "split",
                        "replace", "startswith", "endswith", "count", "index", "isoformat"}
        allowed_nodes = (
            ast.Module, ast.Assign, ast.Expr, ast.For, ast.If, ast.IfExp, ast.Name, ast.Constant,
            ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice, ast.Attribute, ast.Call,
            ast.keyword, ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.And, ast.Or, ast.Not,
            ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.USub, ast.UAdd,
            ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Load, ast.Store,
            ast.ListComp, ast.DictComp, ast.SetComp, ast.comprehension, ast.GeneratorExp,
        )

        try:
            tree = ast.parse(code, mode="exec")
        except SyntaxError as exc:
            raise ValueError(f"Invalid analysis code: {exc.msg}")
        nodes = list(ast.walk(tree))
        if len(nodes) > 3000:
            raise ValueError("Analysis code is too complex")
        for node in nodes:
            if not isinstance(node, allowed_nodes):
                raise ValueError(f"Unsupported analysis syntax: {type(node).__name__}")
            if isinstance(node, ast.Name):
                if node.id.startswith("_") or node.id in {"__builtins__", "eval", "exec", "open", "compile"}:
                    raise ValueError(f"Name is not available in analysis: {node.id}")
            if isinstance(node, ast.Assign):
                protected = {"datasets", "math", "statistics", "collections", "datetime", "re"}
                if not all(isinstance(target, ast.Name) and target.id not in protected for target in node.targets):
                    raise ValueError("Analysis may assign only to local result variables, not datasets or object members")
            if isinstance(node, ast.For) and not isinstance(node.target, ast.Name):
                raise ValueError("Analysis loops may assign only to a local variable")
            if isinstance(node, ast.Attribute):
                if node.attr.startswith("_"):
                    raise ValueError("Private and dunder attributes are not available in analysis")
                if isinstance(node.value, ast.Name) and node.value.id in module_attrs:
                    if node.attr not in module_attrs[node.value.id]:
                        raise ValueError(f"Module attribute is not available: {node.attr}")
                elif node.attr not in safe_methods:
                    raise ValueError(f"Attribute is not available in analysis: {node.attr}")
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id not in safe_builtins:
                    raise ValueError("Only approved built-in analysis functions may be called")
                if isinstance(node.func, ast.Attribute) and node.func.attr not in safe_methods and not (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id in module_attrs
                    and node.func.attr in module_attrs[node.func.value.id]
                ):
                    raise ValueError("Only approved pure data and module functions may be called")

        env: dict[str, Any] = {
            "__builtins__": safe_builtins,
            "datasets": self.datasets,
            "math": math,
            "statistics": statistics,
            "collections": collections,
            "datetime": datetime,
            "re": re,
            "result": None,
        }
        exec(compile(tree, "<genesisai_sandbox>", "exec"), env, env)  # noqa: S102
        return {"result": env.get("result")}

    def _generate_excel_stored(
        self,
        title: str = "Audit Workpaper",
        findings: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return generate_excel_workpaper(
            title=title,
            reconciliation_result=self.last_reconciliation,
            datasets=self.datasets,
            findings=findings,
            output_dir=str(self.output_dir),
        )

    def _generate_pdf_stored(self, title: str, lines: list[str]) -> dict[str, Any]:
        return generate_pdf_report(title=title, lines=lines, output_dir=str(self.output_dir))

    def _sample_stored(
        self,
        dataset_name: str,
        method: str = "monetary_unit",
        sample_size: int = 5,
    ) -> dict[str, Any]:
        return audit_sample(self._get_dataset(dataset_name), method=method, sample_size=sample_size)

    def ollama_tools(self) -> list[dict[str, Any]]:
        """Return tool definitions in Ollama / OpenAI function-calling schema."""
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
            for spec in self._tools.values()
        ]

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a registered tool by name and return JSON-serializable output."""
        if name not in self._tools:
            return {"error": f"Unknown tool: {name}"}
        try:
            result = self._tools[name].func(**arguments)
            payload_hash = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()[:16]
            return {"ok": True, "tool": name, "result_hash": payload_hash, "data": result}
        except Exception as exc:
            return {"ok": False, "tool": name, "error": str(exc)}
