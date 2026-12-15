"""SQLite implementation of the durable job and job-artifact repository."""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from cfturbo_mcp.domain.artifacts import ArtifactRef
from cfturbo_mcp.domain.errors import InvalidJobTransition, JobNotFoundError
from cfturbo_mcp.domain.jobs import TERMINAL_STATES, JobEvent, JobRecord, JobState, utc_now

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    resource TEXT NOT NULL,
    state TEXT NOT NULL,
    stage TEXT NOT NULL,
    parent_job_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    progress REAL,
    progress_message TEXT,
    worker_pid INTEGER,
    solver_pid INTEGER,
    error_code TEXT,
    error_message TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    result_json TEXT,
    next_poll_ms INTEGER,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    state TEXT NOT NULL,
    stage TEXT NOT NULL,
    message TEXT,
    data_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_events_job ON job_events(job_id, seq);
CREATE TABLE IF NOT EXISTS job_artifacts (
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    role TEXT NOT NULL,
    path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    media_type TEXT,
    original_name TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (job_id, sha256, role)
);
"""

_UPDATABLE = {
    "stage",
    "progress",
    "progress_message",
    "worker_pid",
    "solver_pid",
    "error_code",
    "error_message",
    "result",
    "next_poll_ms",
    "cancel_requested",
    "started_at",
    "finished_at",
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class SqliteJobStore:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir.resolve()
        self.db_path = self.state_dir / "mcp.sqlite3"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(_SCHEMA)

    def ping(self) -> bool:
        with self._connect() as connection:
            return connection.execute("SELECT 1").fetchone()[0] == 1

    def count_jobs(self) -> int:
        with self._connect() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])

    @staticmethod
    def _record(row: sqlite3.Row) -> JobRecord:
        return JobRecord(
            id=row["id"],
            operation=row["operation"],
            resource=row["resource"],
            state=JobState(row["state"]),
            stage=row["stage"],
            parent_job_id=row["parent_job_id"],
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
            started_at=_dt(row["started_at"]),
            finished_at=_dt(row["finished_at"]),
            progress=row["progress"],
            progress_message=row["progress_message"],
            worker_pid=row["worker_pid"],
            solver_pid=row["solver_pid"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            cancel_requested=bool(row["cancel_requested"]),
            result=json.loads(row["result_json"]) if row["result_json"] else None,
            next_poll_ms=row["next_poll_ms"],
            payload=json.loads(row["payload_json"]),
        )

    def create_job(
        self,
        operation: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        *,
        parent_job_id: str | None = None,
    ) -> JobRecord:
        operation = operation.strip()
        resource = resource.strip()
        if not operation or not resource:
            raise ValueError("operation and resource must be non-empty")
        now = utc_now()
        job_id = f"job_{secrets.token_hex(8)}"
        body = dict(payload or {})
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs (id, operation, resource, state, stage, parent_job_id,
                                  created_at, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, operation, resource, JobState.QUEUED.value, "submitted", parent_job_id,
                 _iso(now), _iso(now), _json(body)),
            )
            connection.execute(
                "INSERT INTO job_events (job_id, at, state, stage, message) VALUES (?, ?, ?, ?, ?)",
                (job_id, _iso(now), JobState.QUEUED.value, "submitted", "Job queued"),
            )
        job_dir = self.state_dir / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "request.json").write_text(_json({"id": job_id, "operation": operation,
                                                    "resource": resource, "payload": body}) + "\n",
                                              encoding="utf-8")
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._record(row) if row is not None else None

    def require_job(self, job_id: str) -> JobRecord:
        job = self.get_job(job_id)
        if job is None:
            raise JobNotFoundError(f"job not found: {job_id}")
        return job

    def list_jobs(self, limit: int = 20, state: JobState | None = None) -> list[JobRecord]:
        limit = max(1, min(int(limit), 100))
        with self._connect() as connection:
            if state is None:
                rows = connection.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM jobs WHERE state = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (state.value, limit),
                ).fetchall()
        return [self._record(row) for row in rows]

    def events(self, job_id: str, limit: int = 50) -> list[JobEvent]:
        limit = max(1, min(int(limit), 200))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM (SELECT * FROM job_events WHERE job_id = ? ORDER BY seq DESC LIMIT ?) ORDER BY seq",
                (job_id, limit),
            ).fetchall()
        return [
            JobEvent(
                seq=row["seq"], job_id=row["job_id"], at=_dt(row["at"]), state=JobState(row["state"]),
                stage=row["stage"], message=row["message"],
                data=json.loads(row["data_json"]) if row["data_json"] else None,
            )
            for row in rows
        ]

    def _event(self, connection: sqlite3.Connection, job_id: str, state: JobState, stage: str,
               message: str | None = None, data: dict[str, Any] | None = None) -> None:
        connection.execute(
            "INSERT INTO job_events (job_id, at, state, stage, message, data_json) VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, _iso(utc_now()), state.value, stage, message, _json(data) if data else None),
        )

    def transition(self, job_id: str, state: JobState, stage: str, message: str | None = None,
                   **fields: Any) -> JobRecord:
        state = JobState(state)
        now = utc_now()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            current = JobState(row["state"])
            if current in TERMINAL_STATES and state != current:
                raise InvalidJobTransition(f"job {job_id} is already {current.value}")
            allowed = {
                JobState.QUEUED: {JobState.QUEUED, JobState.RUNNING, JobState.CANCELLED, JobState.INTERRUPTED},
                JobState.RUNNING: {JobState.RUNNING, JobState.SUCCEEDED, JobState.FAILED,
                                   JobState.CANCELLED, JobState.INTERRUPTED},
            }
            if current in allowed and state not in allowed[current]:
                raise InvalidJobTransition(f"cannot move job {job_id} from {current.value} to {state.value}")
            assignments = ["state = ?", "stage = ?", "updated_at = ?"]
            values: list[Any] = [state.value, stage, _iso(now)]
            if state == JobState.RUNNING and row["started_at"] is None:
                assignments.append("started_at = ?")
                values.append(_iso(now))
            if state in TERMINAL_STATES:
                assignments.append("finished_at = ?")
                values.append(_iso(now))
            for key, value in fields.items():
                if key not in _UPDATABLE:
                    raise ValueError(f"field is not updatable: {key}")
                column = "result_json" if key == "result" else key
                if key == "result":
                    value = _json(value) if value is not None else None
                elif key == "cancel_requested":
                    value = int(bool(value))
                elif isinstance(value, datetime):
                    value = _iso(value)
                assignments.append(f"{column} = ?")
                values.append(value)
            values.append(job_id)
            connection.execute(f"UPDATE jobs SET {', '.join(assignments)} WHERE id = ?", values)
            self._event(connection, job_id, state, stage, message)
        return self.require_job(job_id)

    def update_job(self, job_id: str, **fields: Any) -> JobRecord:
        if not fields:
            return self.require_job(job_id)
        now = utc_now()
        assignments = ["updated_at = ?"]
        values: list[Any] = [_iso(now)]
        for key, value in fields.items():
            if key not in _UPDATABLE:
                raise ValueError(f"field is not updatable: {key}")
            column = "result_json" if key == "result" else key
            if key == "result":
                value = _json(value) if value is not None else None
            elif key == "cancel_requested":
                value = int(bool(value))
            elif isinstance(value, datetime):
                value = _iso(value)
            assignments.append(f"{column} = ?")
            values.append(value)
        values.append(job_id)
        with self._connect() as connection:
            if connection.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            connection.execute(f"UPDATE jobs SET {', '.join(assignments)} WHERE id = ?", values)
        return self.require_job(job_id)

    def cancel(self, job_id: str) -> JobRecord:
        job = self.require_job(job_id)
        if job.terminal:
            return job
        if job.state == JobState.QUEUED:
            return self.transition(job_id, JobState.CANCELLED, "cancelled", "Cancelled before start")
        with self._connect() as connection:
            connection.execute("UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                               (_iso(utc_now()), job_id))
            self._event(connection, job_id, job.state, job.stage, "Cancellation requested")
        return self.require_job(job_id)

    def attach_artifact(self, job_id: str, ref: ArtifactRef) -> None:
        with self._connect() as connection:
            if connection.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            connection.execute(
                """INSERT OR IGNORE INTO job_artifacts
                   (job_id, sha256, role, path, size_bytes, media_type, original_name, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, ref.sha256, ref.role, ref.path, ref.size_bytes, ref.media_type,
                 ref.original_name, _iso(utc_now())),
            )

    def artifacts(self, job_id: str) -> list[ArtifactRef]:
        self.require_job(job_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM job_artifacts WHERE job_id = ? ORDER BY created_at, role", (job_id,)
            ).fetchall()
        return [
            ArtifactRef(role=row["role"], path=row["path"], sha256=row["sha256"],
                        size_bytes=row["size_bytes"], media_type=row["media_type"],
                        original_name=row["original_name"])
            for row in rows
        ]
