"""Render a report to each requested file and deliver it as an artifact (existing ArtifactService).

A request is a list of specs ``{format, style, content}``: the format picks the writer, ``style`` (prose, table, brief)
and ``content`` (summary, matrix, findings, results, workpaper) pick which part of the report the file carries.
Every file is read back and checked against what it should contain before it is called ready; a file that fails is
reported as failed with the reason and the other files of the turn are still delivered.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

from audit_agent.agent import data_tools
from audit_agent.output import model as m
from audit_agent.output.docx_writer import render_docx
from audit_agent.output.pdf_writer import render_pdf
from audit_agent.output.pptx_writer import render_pptx
from audit_agent.output.text_writers import render_csv, render_md, render_txt
from audit_agent.output.verify import verify
from audit_agent.output.xlsx_writer import render_xlsx
from audit_agent.agent.task_router import DEFAULT_STYLE

FORMATS = ("xlsx", "docx", "pdf", "pptx", "md", "txt", "csv")
KIND = {"xlsx": "workpaper", "docx": "report", "pdf": "report", "pptx": "presentation", "md": "report", "txt": "report", "csv": "export"}
NAMES = {"xlsx": "workpaper", "docx": "report", "pdf": "report", "pptx": "summary", "md": "report", "txt": "report", "csv": "table"}
CONTENT_NAMES = {"matrix": "matrix", "findings": "findings", "summary": "summary", "results": "results", "workpaper": "workpaper"}


def specs_from(wanted: list[Any] | None) -> list[dict[str, Any]]:
    """Accept bare format names (older callers) or full specs; drop duplicates and unknown formats."""
    out: dict[str, dict[str, Any]] = {}
    for item in wanted or []:
        spec = {"format": item, "style": None, "content": None} if isinstance(item, str) else dict(item)
        if spec.get("format") in FORMATS and spec["format"] not in out:
            spec["style"] = spec.get("style") or DEFAULT_STYLE[spec["format"]]
            out[spec["format"]] = spec
    return list(out.values())


def deliver(service: Any, prepared: Any, stream: Any, report: dict[str, Any], wanted: list[Any], *, base: str,
            dataset_ids: list[str] | None = None, operation_id: str | None = None, step: int = data_tools.FILE_STEP,
            stream_rows: Callable[[str], Iterable[list[Any]]] | None = None) -> list[dict[str, Any]]:
    records = []
    stem = m.slug(base, "report")
    for spec in specs_from(wanted):
        fmt, content = spec["format"], spec.get("content")
        shaped = m.shape(report, spec["style"], content)

        def write(target: Path, fmt: str = fmt, shaped: dict[str, Any] = shaped, content: str | None = content) -> None:
            if fmt == "xlsx":
                rendered = render_xlsx(shaped, target, stream_rows)
            elif fmt == "csv":
                rendered = render_csv(shaped, target, content, stream_rows)
            else:
                rendered = {"docx": render_docx, "pdf": render_pdf, "pptx": render_pptx, "md": render_md, "txt": render_txt}[fmt](shaped, target)
            problem = verify(shaped, fmt, target, rendered)
            if problem:
                raise ValueError(problem)
        role = CONTENT_NAMES.get(content or "", NAMES[fmt]) if content else NAMES[fmt]
        records.append(data_tools.make_artifact(
            service, prepared, stream, filename=f"{stem}_{role}.{fmt}", file_type=fmt, kind=KIND[fmt], description=report["title"],
            dataset_ids=dataset_ids or [], operation_id=operation_id, generator=f"output.render_{fmt}", writer=write))
    return data_tools.publish_artifacts(service, prepared, stream, records, step=step)
