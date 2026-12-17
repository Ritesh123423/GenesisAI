"""Built-in workpaper templates and deterministic audit procedures.

The catalog is intentionally code-backed: these entries describe generators
that ship with GenesisAI, rather than editable claims stored in the database.
"""

from __future__ import annotations

from typing import Any


WORKPAPER_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "bank_book_reconciliation",
        "template_id": "bank_book_reconciliation",
        "name": "Bank and book reconciliation workpaper",
        "audit_area": "Cash & Bank",
        "format": "xlsx",
        "version": "1.0",
        "engine": "multi_pass_reconcile",
        "status": "READY",
        "description": "28-sheet, source-traceable bank and book reconciliation with two-way registers, queries, grouped allocations and control checks.",
    },
    {
        "id": "standard_audit_workpaper",
        "template_id": "standard_audit_workpaper",
        "name": "Standard audit workpaper",
        "audit_area": "General audit",
        "format": "xlsx",
        "version": "1.0",
        "engine": "generate_excel_workpaper",
        "status": "READY",
        "description": "Excel workpaper for recorded objectives, procedures, results, exceptions and conclusions.",
    },
    {
        "id": "executive_audit_memo",
        "template_id": "executive_audit_memo",
        "name": "Executive audit memo",
        "audit_area": "Reporting",
        "format": "pdf",
        "version": "1.0",
        "engine": "generate_pdf_report",
        "status": "READY",
        "description": "PDF summary of the recorded workpaper objective, procedure performed and conclusion.",
    },
)


AUDIT_PROCEDURES: tuple[dict[str, Any], ...] = (
    {
        "id": "reconciliation",
        "name": "Bank and book reconciliation",
        "audit_area": "Cash & Bank",
        "engine": "multi_pass_reconcile",
        "status": "READY",
        "deterministic": True,
    },
    {
        "id": "duplicates",
        "name": "Duplicate transaction detection",
        "audit_area": "Accounts Payable",
        "engine": "detect_duplicates",
        "status": "READY",
        "deterministic": True,
    },
    {
        "id": "anomalies",
        "name": "Statistical anomaly review",
        "audit_area": "Analytical procedures",
        "engine": "detect_anomalies",
        "status": "READY",
        "deterministic": True,
    },
    {
        "id": "sampling",
        "name": "Audit sampling",
        "audit_area": "Testing",
        "engine": "audit_sample",
        "status": "READY",
        "deterministic": True,
    },
    {
        "id": "profile",
        "name": "Dataset profiling and data quality",
        "audit_area": "Planning",
        "engine": "profile_dataset",
        "status": "READY",
        "deterministic": True,
    },
    {
        "id": "pdf",
        "name": "Document evidence extraction",
        "audit_area": "Evidence",
        "engine": "read_pdf",
        "status": "READY",
        "deterministic": True,
    },
)


def list_workpaper_templates() -> list[dict[str, Any]]:
    """Return fresh JSON-ready template records for API responses."""
    return [dict(template) for template in WORKPAPER_TEMPLATES]


def list_audit_procedures() -> list[dict[str, Any]]:
    """Return fresh JSON-ready procedure records for API responses."""
    return [dict(procedure) for procedure in AUDIT_PROCEDURES]
