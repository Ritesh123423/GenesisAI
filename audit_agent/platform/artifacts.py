"""Artifact delivery: real generated files, owned by an engagement, downloadable safely.

Any assistant task that produces a file does so through ``create`` (the file is
written by a generator callable) or ``adopt`` (an existing generator already wrote
one). Either way the service

  * stores the file under ``<output>/artifacts/<engagement>/<artifact>/<name>``,
  * checks that the file exists, is not empty and looks like its type,
  * records metadata, and
  * reports ``READY`` only after those checks pass. Otherwise it records ``FAILED``
    with the reason and exposes no download.

Downloads are always resolved through the artifact record and the caller's
engagement, never from a path or file name supplied by the client.

A file that is changed (``revise``) keeps every version it ever had, with who changed
it, when, in which words, why and on what evidence. A change takes the sign-off away,
and nobody signs off a file they made or changed (``review``).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import threading
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

CONTRACT_VERSION = 1
MIME_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf", "csv": "text/csv; charset=utf-8", "json": "application/json",
    "md": "text/markdown; charset=utf-8", "txt": "text/plain; charset=utf-8",
}
ZIP_TYPES = {"xlsx", "docx", "pptx"}
MAX_ARTIFACT_BYTES = 200 * 1024 * 1024
_SAFE_ID = re.compile(r"^[\w-]{1,64}$")
_VERSION = ("artifact_id", "version", "stored", "size_bytes", "sha256", "made_by", "made_at", "request", "reason", "evidence", "review_status", "reviewed_by", "reviewed_at", "review_note")
_KEEP = f"INSERT OR IGNORE INTO artifact_versions({', '.join(_VERSION)}) VALUES ({', '.join(':' + c for c in _VERSION)})"


class ArtifactError(ValueError):
    """A request the service refuses, with a message fit to show."""


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def safe_filename(name: str, extension: str) -> str:
    """A plain file name: no directories, no control characters, a known extension."""
    stem = Path(str(name or "").replace("\\", "/")).name
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", stem)
    stem = re.sub(r"[^A-Za-z0-9 .()_\-]+", "_", stem).strip(" ._") or "genesisai_output"
    return f"{stem[:120]}.{extension}"


def verify_file(path: Path, file_type: str) -> str | None:
    """Why the file cannot be delivered, or None when it looks sound."""
    try:
        if not path.is_file():
            return "The file was not written."
        size = path.stat().st_size
        if size == 0:
            return "The file is empty."
        if size > MAX_ARTIFACT_BYTES:
            return f"The file is larger than the {MAX_ARTIFACT_BYTES // (1024 * 1024)} MB limit."
        with path.open("rb") as handle:
            head = handle.read(8)
        if file_type in ZIP_TYPES:
            if not zipfile.is_zipfile(path):
                return f"The file is not a valid {file_type.upper()} package."
            with zipfile.ZipFile(path) as package:
                if package.testzip() is not None or "[Content_Types].xml" not in package.namelist():
                    return f"The {file_type.upper()} package is damaged."
            problem = _open_package(path, file_type)
            if problem:
                return problem
        elif file_type == "pdf" and not head.startswith(b"%PDF"):
            return "The file is not a valid PDF."
        elif file_type in {"md", "txt", "csv"}:
            import codecs
            with path.open("rb") as handle:  # the first megabyte must be valid UTF-8 text
                codecs.getincrementaldecoder("utf-8")().decode(handle.read(1 << 20))
        elif file_type == "json":
            json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return f"The file could not be checked ({type(exc).__name__})."
    return None


def _open_package(path: Path, file_type: str) -> str | None:
    """Open an Office file with the library that reads it, so a package that merely unzips is not accepted."""
    if file_type == "xlsx":
        from openpyxl import load_workbook
        if not load_workbook(path, read_only=True).sheetnames:
            return "The workbook has no sheets."
    elif file_type == "pptx":
        from pptx import Presentation
        if not len(Presentation(str(path)).slides):
            return "The presentation has no slides."
    elif file_type == "docx":
        from xml.etree import ElementTree
        with zipfile.ZipFile(path) as package:
            if "word/document.xml" not in package.namelist():
                return "The Word file has no document body."
            ElementTree.fromstring(package.read("word/document.xml"))
    return None


class ArtifactService:
    def __init__(self, output_dir: str | Path) -> None:
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.root = self.output_dir / "artifacts"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db_path = self.output_dir / "artifacts.sqlite3"
        self._lock = threading.Lock()
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS artifacts ("
                "id TEXT PRIMARY KEY, engagement_id TEXT NOT NULL, org_id TEXT, session_id TEXT, turn_id TEXT, "
                "created_by TEXT, filename TEXT NOT NULL, stored_name TEXT NOT NULL, file_type TEXT NOT NULL, "
                "mime_type TEXT NOT NULL, kind TEXT, description TEXT, status TEXT NOT NULL, error TEXT, "
                "size_bytes INTEGER, sha256 TEXT, evidence_ids TEXT NOT NULL DEFAULT '[]', "
                "dataset_ids TEXT NOT NULL DEFAULT '[]', operation_id TEXT, generator TEXT, created_at TEXT NOT NULL, "
                "completed_at TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS artifacts_scope ON artifacts(engagement_id, session_id, created_at)")
            held = {r["name"] for r in db.execute("PRAGMA table_info(artifacts)")}
            for column, kind in (("version", "INTEGER NOT NULL DEFAULT 1"), ("review_status", "TEXT NOT NULL DEFAULT 'DRAFT'"), ("reviewed_by", "TEXT"), ("reviewed_at", "TEXT")):
                if column not in held:
                    db.execute(f"ALTER TABLE artifacts ADD COLUMN {column} {kind}")
            db.execute(
                "CREATE TABLE IF NOT EXISTS artifact_versions ("
                "artifact_id TEXT NOT NULL, version INTEGER NOT NULL, stored TEXT NOT NULL, size_bytes INTEGER, sha256 TEXT, "
                "made_by TEXT, made_at TEXT, request TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', "
                "evidence TEXT NOT NULL DEFAULT '', review_status TEXT NOT NULL DEFAULT 'DRAFT', reviewed_by TEXT, reviewed_at TEXT, "
                "review_note TEXT NOT NULL DEFAULT '', PRIMARY KEY (artifact_id, version))")
        try:
            self.db_path.chmod(0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    # -------------------------------------------------------------- creation

    def create(self, *, engagement_id: str, org_id: str | None, user_id: str | None, filename: str, file_type: str,
               generator: Callable[[Path], Any], kind: str = "output", description: str = "",
               session_id: str | None = None, turn_id: str | None = None, evidence_ids: list[str] | None = None,
               dataset_ids: list[str] | None = None, operation_id: str | None = None,
               generator_name: str | None = None) -> dict[str, Any]:
        """Run ``generator(target_path)`` and record the result. Never raises for a generation failure."""
        file_type = file_type.lower().lstrip(".")
        if file_type not in MIME_TYPES:
            raise ArtifactError(f"Files of type '{file_type}' cannot be delivered. Supported: {sorted(MIME_TYPES)}.")
        if not _SAFE_ID.match(engagement_id or ""):
            raise ArtifactError("A valid engagement is required.")
        artifact_id = uuid.uuid4().hex
        name = safe_filename(filename, file_type)
        folder = self.root / engagement_id / artifact_id
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = folder / name
        with self._lock, closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO artifacts(id, engagement_id, org_id, session_id, turn_id, created_by, filename, stored_name, "
                "file_type, mime_type, kind, description, status, evidence_ids, dataset_ids, operation_id, generator, "
                "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (artifact_id, engagement_id, org_id, session_id, turn_id, user_id, name, name, file_type,
                 MIME_TYPES[file_type], kind, description[:500], "GENERATING", json.dumps(evidence_ids or []),
                 json.dumps(dataset_ids or []), operation_id, generator_name, _now()))
        error: str | None = None
        try:
            generator(target)
            error = verify_file(target, file_type)
        except Exception as exc:  # a generator failure is reported, not raised
            error = f"The file could not be generated ({type(exc).__name__}: {str(exc)[:200]})."
        if error:
            shutil.rmtree(folder, ignore_errors=True)
            self._finish(artifact_id, "FAILED", error=error)
        else:
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            self._finish(artifact_id, "READY", size=target.stat().st_size, digest=digest)
        return self.get(artifact_id) or {}

    def adopt(self, source: str | Path, **kwargs: Any) -> dict[str, Any]:
        """Take a file an existing generator has already written."""
        source_path = Path(source)
        if not source_path.is_file():
            kwargs.setdefault("filename", source_path.name or "output")

            def missing(_: Path) -> None:
                raise FileNotFoundError("the generator reported success but no file exists")
            return self.create(file_type=kwargs.pop("file_type", source_path.suffix.lstrip(".") or "txt"),
                               generator=missing, **kwargs)
        kwargs.setdefault("filename", source_path.name)
        file_type = kwargs.pop("file_type", None) or source_path.suffix.lstrip(".")
        return self.create(file_type=file_type, generator=lambda target: shutil.copyfile(source_path, target), **kwargs)

    def revise(self, engagement_id: str, artifact_id: str, writer: Callable[[Path], Any], *, by: str | None = None, request: str = "",
               reason: str = "", evidence: str = "") -> dict[str, Any]:
        """Change a delivered file in place. ``writer`` works on a copy, which takes the place of the file only when it is
        sound; every version before it is kept and can be opened (see ``versions``). The file loses its sign-off and waits for a
        review. Raises ArtifactError, with the file as it was."""
        path, record = self.locate(engagement_id, artifact_id)
        draft, kept = path.with_name(f"draft-{uuid.uuid4().hex}.{record['file_type']}"), path
        try:
            shutil.copyfile(path, draft)
            try:
                writer(draft)
                error = verify_file(draft, record["file_type"])
            except Exception as exc:  # reported like a failure to create a file
                error = f"The file could not be changed ({type(exc).__name__}: {str(exc)[:200]})."
            if error:
                raise ArtifactError(error)
            digest, size = hashlib.sha256(draft.read_bytes()).hexdigest(), draft.stat().st_size
            held = self._history(record, path)
            version = held[-1]["version"]
            kept = self._stored(record, version)
            kept.parent.mkdir(exist_ok=True, mode=0o700)
            shutil.copyfile(path, kept)
            draft.replace(path)
            with self._lock, closing(self._connect()) as db, db:
                db.executemany(_KEEP, [*held, {"artifact_id": artifact_id, "version": version + 1, "stored": self._stored(record, version + 1).name, "size_bytes": size, "sha256": digest, "made_by": by,
                                               "made_at": _now(), "request": request[:4000], "reason": reason[:2000], "evidence": evidence[:2000], "review_status": "PENDING_REVIEW", "reviewed_by": None,
                                               "reviewed_at": None, "review_note": ""}])
                db.execute("UPDATE artifacts SET version=?, review_status='PENDING_REVIEW', reviewed_by=NULL, reviewed_at=NULL, size_bytes=?, sha256=?, completed_at=? WHERE id=?",
                           (version + 1, size, digest, _now(), artifact_id))
        except sqlite3.Error:                            # a version nobody can name is no version: the file is what it was
            if kept != path:
                shutil.copyfile(kept, path)
            raise
        finally:
            draft.unlink(missing_ok=True)
        return self.get(artifact_id) or {}

    # -------------------------------------------------------------- versions and review

    def _stored(self, record: dict[str, Any], version: int) -> Path:
        """Where an earlier version of a file is kept."""
        return self.root / record["engagement_id"] / record["id"] / "versions" / f"{version:04d}.{record['file_type']}"

    def _history(self, record: dict[str, Any], path: Path) -> list[dict[str, Any]]:
        """The versions of a file, the first one first. One that was changed before they were all kept has the copy made then."""
        with closing(self._connect()) as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM artifact_versions WHERE artifact_id=? ORDER BY version", (record["id"],))]
        if rows:
            return rows
        blank = {"artifact_id": record["id"], "request": "", "reason": "", "evidence": "", "review_note": "", "reviewed_by": None, "reviewed_at": None, "review_status": "DRAFT"}
        first = {**blank, "version": 1, "stored": self._stored(record, 1).name, "size_bytes": record["size_bytes"], "sha256": record["sha256"], "made_by": record["created_by"],
                 "made_at": record["created_at"], **{k: record[k] for k in ("review_status", "reviewed_by", "reviewed_at")}}
        once = path.parent / "previous" / path.name
        if not once.is_file():
            return [first]
        before = {**blank, "version": 1, "stored": f"../previous/{path.name}", "size_bytes": once.stat().st_size, "sha256": hashlib.sha256(once.read_bytes()).hexdigest(), "made_by": record["created_by"], "made_at": None}
        return [before, {**first, "version": 2, "stored": self._stored(record, 2).name, "made_at": record["completed_at"]}]

    def versions(self, engagement_id: str, artifact_id: str) -> list[dict[str, Any]]:
        """Every version of a file, the newest first."""
        path, record = self.locate(engagement_id, artifact_id)
        return self._history(record, path)[::-1]

    def locate_version(self, engagement_id: str, artifact_id: str, version: int) -> tuple[Path, dict[str, Any]]:
        """The file of one version, for a download: whole and unchanged, or not at all."""
        path, record = self.locate(engagement_id, artifact_id)
        held = self._history(record, path)
        one = next((v for v in held if v["version"] == version), None)
        if one is None:
            raise LookupError("This file has no such version.")
        if one is held[-1]:
            return path, record
        kept = (path.parent / "versions" / one["stored"]).resolve()
        if path.parent.resolve() not in kept.parents or not kept.is_file():
            raise LookupError("The stored file of this version is no longer available.")
        if hashlib.sha256(kept.read_bytes()).hexdigest() != one["sha256"]:
            raise ArtifactError("The stored file of this version has changed since it was kept and will not be delivered.")
        stem, _, ending = record["filename"].rpartition(".")
        return kept, {**record, **{k: one[k] for k in ("version", "size_bytes", "sha256")}, "filename": f"{stem} (version {version}).{ending}"}

    def previous(self, engagement_id: str, artifact_id: str) -> Path | None:
        """The version before the last change, or None when the file was never changed."""
        held = self.versions(engagement_id, artifact_id)
        return self.locate_version(engagement_id, artifact_id, held[1]["version"])[0] if len(held) > 1 else None

    def review(self, engagement_id: str, artifact_id: str, user_id: str, action: str, sha256: str = "", note: str = "") -> dict[str, Any]:
        """Sign a file off or send it back. Nobody does that with a file they made or changed themselves.

        ``sha256``: the version the reviewer looked at. Was the file changed since, nothing is signed."""
        status = {"approve": "APPROVED", "reject": "REJECTED"}.get(action)
        if status is None:
            raise ArtifactError("A file is approved or rejected.")
        path, record = self.locate(engagement_id, artifact_id)
        held = self._history(record, path)
        if user_id in {record["created_by"], *(v["made_by"] for v in held)}:
            raise PermissionError("You prepared or changed this workpaper, so somebody else of the audit team has to review it.")
        if sha256 and sha256 != record["sha256"]:
            raise ArtifactError("The workpaper was changed after you opened it. Please look at the newest version first.")
        now = _now()
        with self._lock, closing(self._connect()) as db, db:
            done = db.execute("UPDATE artifacts SET review_status=?, reviewed_by=?, reviewed_at=? WHERE id=? AND version=?", (status, user_id, now, artifact_id, record["version"]))
            if not done.rowcount:
                raise ArtifactError("The workpaper was changed after you opened it. Please look at the newest version first.")
            db.executemany(_KEEP, held)                  # a file that was never changed has its one version written down now
            db.execute("UPDATE artifact_versions SET review_status=?, reviewed_by=?, reviewed_at=?, review_note=? WHERE artifact_id=? AND version=?",
                       (status, user_id, now, note[:2000], artifact_id, held[-1]["version"]))
        return self.get(artifact_id) or {}

    def _finish(self, artifact_id: str, status: str, *, error: str | None = None, size: int | None = None,
                digest: str | None = None) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("UPDATE artifacts SET status=?, error=?, size_bytes=?, sha256=?, completed_at=? WHERE id=?",
                       (status, error, size, digest, _now(), artifact_id))

    # --------------------------------------------------------------- reading

    def _row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["evidence_ids"] = json.loads(data["evidence_ids"] or "[]")
        data["dataset_ids"] = json.loads(data["dataset_ids"] or "[]")
        return data

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        if not _SAFE_ID.match(artifact_id or ""):
            return None
        with closing(self._connect()) as db:
            return self._row(db.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone())

    def list(self, engagement_id: str, session_id: str | None = None, offset: int = 0,
             limit: int = 50) -> tuple[list[dict[str, Any]], int]:
        where, args = "engagement_id=?", [engagement_id]
        if session_id:
            where += " AND session_id=?"
            args.append(session_id)
        with closing(self._connect()) as db:
            total = db.execute(f"SELECT COUNT(*) FROM artifacts WHERE {where}", args).fetchone()[0]
            rows = db.execute(f"SELECT * FROM artifacts WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                              (*args, max(1, min(limit, 200)), max(0, offset))).fetchall()
        return [self._row(r) for r in rows], total  # type: ignore[misc]

    def locate(self, engagement_id: str, artifact_id: str) -> tuple[Path, dict[str, Any]]:
        """The file for a download. Refuses another engagement's artifact as if it did not exist."""
        record = self.get(artifact_id)
        if not record or record["engagement_id"] != engagement_id:
            raise LookupError("That file was not found in this engagement.")
        if record["status"] != "READY":
            raise ArtifactError(record.get("error") or "That file is not ready.")
        path = (self.root / record["engagement_id"] / record["id"] / record["stored_name"]).resolve()
        try:
            path.relative_to(self.root.resolve())
        except ValueError:
            raise LookupError("That file was not found in this engagement.")
        if not path.is_file():
            raise LookupError("The stored file is no longer available.")
        if record["size_bytes"] is not None and path.stat().st_size != record["size_bytes"]:
            raise ArtifactError("The stored file has changed since it was created and will not be delivered.")
        return path, record

    @staticmethod
    def public(record: dict[str, Any]) -> dict[str, Any]:
        """The contract an interface reads. Internal names and paths are never included."""
        ready = record["status"] == "READY"
        link = f"/api/engagements/{record['engagement_id']}/artifacts/{record['id']}/download"
        return {
            "contract_version": CONTRACT_VERSION, "artifact_id": record["id"], "filename": record["filename"],
            "file_type": record["file_type"], "mime_type": record["mime_type"], "size_bytes": record["size_bytes"],
            "status": record["status"], "error": record["error"], "kind": record["kind"],
            "description": record["description"], "download_url": link if ready else None,
            "engagement_id": record["engagement_id"], "session_id": record["session_id"], "turn_id": record["turn_id"],
            "lineage": {"evidence_ids": record["evidence_ids"], "dataset_ids": record["dataset_ids"],
                        "operation_id": record["operation_id"], "generator": record["generator"]},
            "sha256": record["sha256"], "created_at": record["created_at"], "completed_at": record["completed_at"],
            "version": record["version"], "review_status": record["review_status"], "versions_url": link.replace("/download", "/versions") if ready else None,
        }
