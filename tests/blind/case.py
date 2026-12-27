"""The contract between a blind case and the evaluator.

A case writes client files into a folder and returns an answer key. The system under test is given only the folder of files
and the request, worded as a user would word it: the objective, never the procedures. The key stays with the evaluator.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


@dataclass
class Figure:
    """A figure a correct piece of work must report."""
    label: str
    value: float
    tolerance: float = 1.0


@dataclass
class Flag:
    """Something a correct piece of work must raise. ``names``: any one of these identifies it (an invoice number, a person,
    a code). Use identifiers exactly as they are written in the files."""
    names: list[str]
    why: str


@dataclass
class Key:
    figures: list[Figure] = field(default_factory=list)
    flags: list[Flag] = field(default_factory=list)
    clean: list[str] = field(default_factory=list)      # identifiers that must not be raised: they are in order
    must_say: list[str] = field(default_factory=list)   # regexes the reply must match (e.g. a stated limitation)


@dataclass
class Case:
    name: str
    area: str
    request: str
    build: Callable[[random.Random, Path], Key]
