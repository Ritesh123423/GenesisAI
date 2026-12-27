"""Structured task contracts and results that agents exchange.

An agent receives a TaskContract and returns an AgentResult. Results are plain data (JSON-serialisable), so
they can be stored, replayed, reviewed and reused by later tasks. A completed task is not a verified task:
only the independent reviewer sets VERIFIED.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Status(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"            # the agent produced its output
    PARTIAL = "partially_completed"    # some of the output could not be produced
    VERIFIED = "verified"              # the independent reviewer re-performed it and found no problem
    REQUIRES_REVIEW = "requires_review"  # the reviewer, or the agent itself, found something a person must look at
    BLOCKED = "blocked"                # a dependency failed or needed input is missing
    UNRESOLVED = "unresolved"          # the agent failed after its retries
    CANCELLED = "cancelled"


DONE = {Status.COMPLETED, Status.PARTIAL, Status.VERIFIED, Status.REQUIRES_REVIEW}


@dataclass
class Ref:
    """Where a figure or a statement came from: file, sheet, cell or row, page."""

    source: str
    location: str = ""
    label: str = ""

    def __str__(self) -> str:
        return " › ".join(p for p in (self.source, self.location) if p) + (f" ({self.label})" if self.label else "")


@dataclass
class Finding:
    title: str
    detail: str
    severity: str = "info"            # info | low | medium | high
    area: str = ""
    refs: list[str] = field(default_factory=list)
    figures: dict[str, float] = field(default_factory=dict)
    agent: str = ""
    kind: str = "observation"         # observation | exception | missing_information | recommendation


@dataclass
class TaskContract:
    agent: str
    objective: str
    engagement_id: str = ""
    evidence: list[str] = field(default_factory=list)
    inputs: dict[str, Any] = field(default_factory=dict)
    expected_output: str = ""
    depends_on: list[str] = field(default_factory=list)
    restrictions: list[str] = field(default_factory=list)
    verification: list[str] = field(default_factory=list)
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: Status = Status.PENDING
    retries: int = 1

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["status"] = self.status.value
        return out


@dataclass
class AgentResult:
    task_id: str
    agent: str
    status: Status
    summary: str = ""
    output: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)      # what could not be done, and why
    used_model: str = ""                                  # empty when the work was fully deterministic
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["status"] = self.status.value
        return out
