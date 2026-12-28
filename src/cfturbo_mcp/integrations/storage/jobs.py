"""SQLite implementation of the durable job and job-artifact repository."""

from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, overload

from cfturbo_mcp.integrations.windows.processes import process_is_alive
from cfturbo_mcp.modules.jobs.models import TERMINAL_STATES, JobEvent, JobRecord, JobState, utc_now
from cfturbo_mcp.shared.artifacts import ArtifactRef
from cfturbo_mcp.shared.errors import InvalidJobTransition, JobCancelled, JobNotFoundError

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
    worker_process_start_time REAL,
    solver_pid INTEGER,
    error_code TEXT,
    error_message TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    lease_owner TEXT,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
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
    "worker_process_start_time",
    "solver_pid",
    "error_code",
    "error_message",
    "result",
    "next_poll_ms",
    "cancel_requested",
    "lease_owner",
    "lease_expires_at",
    "heartbeat_at",
    "started_at",
    "finished_at",
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@overload
def _dt(value: str) -> datetime: ...


@overload
def _dt(value: None) -> None: ...


@overload
def _dt(value: str | None) -> datetime | None: ...


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
        is not None
    )


def _has_active_column(connection: sqlite3.Connection, name: str) -> bool:
    if not _table_exists(connection, name):
        return False
    return "active" in {row["name"] for row in connection.execute(f"PRAGMA table_info({name})").fetchall()}


def _set_design_effects(connection: sqlite3.Connection, job_id: str, *, active: bool) -> None:
    """Make job-owned design effects visible only after a committed success."""
    if _has_active_column(connection, "designs"):
        connection.execute(
            "UPDATE designs SET active = ? WHERE created_by_job_id = ?",
            (int(active), job_id),
        )
    if _has_active_column(connection, "design_links"):
        connection.execute(
            "UPDATE design_links SET active = ? WHERE job_id = ?",
            (int(active), job_id),
        )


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
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(jobs)").fetchall()}
            for name, declaration in {
                "lease_owner": "TEXT",
                "lease_expires_at": "TEXT",
                "heartbeat_at": "TEXT",
                "worker_process_start_time": "REAL",
            }.items():
                if name not in columns:
                    connection.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")

    def ping(self) -> bool:
        with self._connect() as connection:
            return bool(connection.execute("SELECT 1").fetchone()[0] == 1)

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
            worker_process_start_time=row["worker_process_start_time"],
            solver_pid=row["solver_pid"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            cancel_requested=bool(row["cancel_requested"]),
            lease_owner=row["lease_owner"],
            lease_expires_at=_dt(row["lease_expires_at"]),
            heartbeat_at=_dt(row["heartbeat_at"]),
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
        job_dir = self.state_dir / "jobs" / job_id
        try:
            job_dir.mkdir(parents=True, exist_ok=False)
            (job_dir / "request.json").write_text(
                _json({"id": job_id, "operation": operation, "resource": resource, "payload": body}) + "\n",
                encoding="utf-8",
            )
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, operation, resource, state, stage, parent_job_id,
                                      created_at, updated_at, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        operation,
                        resource,
                        JobState.QUEUED.value,
                        "submitted",
                        parent_job_id,
                        _iso(now),
                        _iso(now),
                        _json(body),
                    ),
                )
                connection.execute(
                    "INSERT INTO job_events (job_id, at, state, stage, message) VALUES (?, ?, ?, ?, ?)",
                    (job_id, _iso(now), JobState.QUEUED.value, "submitted", "Job queued"),
                )
        except Exception:
            if job_dir.is_dir():
                shutil.rmtree(job_dir, ignore_errors=True)
            raise
        return self.require_job(job_id)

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
                seq=row["seq"],
                job_id=row["job_id"],
                at=_dt(row["at"]),
                state=JobState(row["state"]),
                stage=row["stage"],
                message=row["message"],
                data=json.loads(row["data_json"]) if row["data_json"] else None,
            )
            for row in rows
        ]

    def _event(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        state: JobState,
        stage: str,
        message: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO job_events (job_id, at, state, stage, message, data_json) VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, _iso(utc_now()), state.value, stage, message, _json(data) if data else None),
        )

    def transition(
        self, job_id: str, state: JobState, stage: str, message: str | None = None, **fields: Any
    ) -> JobRecord:
        state = JobState(state)
        now = utc_now()
        with self._connect() as connection:
            # BEGIN IMMEDIATE makes the read/check/update sequence one write
            # transaction.  A deferred SELECT followed by an unconditional
            # UPDATE allowed a concurrent cancel to be overwritten.
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            current = JobState(row["state"])
            if current in TERMINAL_STATES:
                raise InvalidJobTransition(f"job {job_id} is already {current.value}")
            allowed = {
                JobState.QUEUED: {JobState.QUEUED, JobState.RUNNING, JobState.CANCELLED, JobState.INTERRUPTED},
                JobState.RUNNING: {
                    JobState.RUNNING,
                    JobState.SUCCEEDED,
                    JobState.FAILED,
                    JobState.CANCELLED,
                    JobState.INTERRUPTED,
                },
            }
            if current in allowed and state not in allowed[current]:
                raise InvalidJobTransition(f"cannot move job {job_id} from {current.value} to {state.value}")
            # A cancel request accepted while the job is RUNNING must win if
            # it commits before this completion transaction starts. The check
            # and the terminal update share BEGIN IMMEDIATE, so a cancel that
            # arrives after this commit observes a terminal job instead.
            if current == JobState.RUNNING and state == JobState.SUCCEEDED and row["cancel_requested"]:
                raise JobCancelled("job cancellation was requested before completion was committed")
            if state in TERMINAL_STATES:
                # Activating/hiding job-owned design effects is in this same
                # transaction as the terminal job state. A crash can no longer
                # leave an INTERRUPTED job with active designs or links.
                _set_design_effects(connection, job_id, active=state == JobState.SUCCEEDED)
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
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT state FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            if JobState(row["state"]) in TERMINAL_STATES:
                raise InvalidJobTransition(f"cannot update terminal job {job_id} ({row['state']})")
            connection.execute(f"UPDATE jobs SET {', '.join(assignments)} WHERE id = ?", values)
        return self.require_job(job_id)

    def cancel(self, job_id: str) -> JobRecord:
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            current = JobState(row["state"])
            if current == JobState.QUEUED:
                connection.execute(
                    """UPDATE jobs
                       SET state = ?, stage = ?, updated_at = ?, finished_at = ?, next_poll_ms = NULL
                       WHERE id = ? AND state = ?""",
                    (JobState.CANCELLED.value, "cancelled", _iso(now), _iso(now), job_id, JobState.QUEUED.value),
                )
                self._event(connection, job_id, JobState.CANCELLED, "cancelled", "Cancelled before start")
            elif current not in TERMINAL_STATES:
                connection.execute(
                    "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                    (_iso(now), job_id),
                )
                self._event(connection, job_id, current, row["stage"], "Cancellation requested")
        return self.require_job(job_id)

    def claim(
        self,
        job_id: str,
        owner: str,
        *,
        lease_seconds: float = 30.0,
        worker_pid: int | None = None,
        worker_process_start_time: float | None = None,
    ) -> JobRecord | None:
        """Atomically turn one queued job into this worker's running lease."""
        now = utc_now()
        expires = now + timedelta(seconds=lease_seconds)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                """UPDATE jobs
                   SET state = ?, stage = 'starting', updated_at = ?,
                       started_at = COALESCE(started_at, ?),
                       lease_owner = ?, lease_expires_at = ?, heartbeat_at = ?,
                       worker_pid = COALESCE(?, worker_pid),
                       worker_process_start_time = COALESCE(?, worker_process_start_time),
                       progress_message = ?, next_poll_ms = ?
                   WHERE id = ? AND state = ?""",
                (
                    JobState.RUNNING.value,
                    _iso(now),
                    _iso(now),
                    owner,
                    _iso(expires),
                    _iso(now),
                    worker_pid,
                    worker_process_start_time,
                    "Detached worker claimed job",
                    1000,
                    job_id,
                    JobState.QUEUED.value,
                ),
            )
            if changed.rowcount != 1:
                return None
            self._event(
                connection,
                job_id,
                JobState.RUNNING,
                "starting",
                "Detached worker claimed job",
                {"owner": owner},
            )
        return self.require_job(job_id)

    def renew_lease(self, job_id: str, owner: str, *, lease_seconds: float = 30.0) -> bool:
        now = utc_now()
        expires = now + timedelta(seconds=lease_seconds)
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE jobs
                   SET lease_expires_at = ?, heartbeat_at = ?, updated_at = ?
                   WHERE id = ? AND state = ? AND lease_owner = ?""",
                (_iso(expires), _iso(now), _iso(now), job_id, JobState.RUNNING.value, owner),
            )
            return cursor.rowcount == 1

    def recover_stale_jobs(self, *, job_id: str | None = None, max_queued_age_seconds: float = 300.0) -> list[str]:
        """Mark abandoned queued/running work as interrupted.

        This is deliberately conservative: a job is only interrupted when its
        lease has expired (or it never got a lease after the launch grace
        period).  Requeuing is not attempted because a previous worker or
        external solver may still be alive; callers can submit a new job.
        """
        now = utc_now()
        recovered: list[str] = []
        sql = "SELECT * FROM jobs WHERE state IN (?, ?)"
        params: list[Any] = [JobState.QUEUED.value, JobState.RUNNING.value]
        if job_id is not None:
            sql += " AND id = ?"
            params.append(job_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(sql, params).fetchall()
            for row in rows:
                state = JobState(row["state"])
                reason: str | None = None
                if state == JobState.RUNNING:
                    expires = _dt(row["lease_expires_at"])
                    if expires is not None and expires <= now:
                        # A long-running worker may lose several heartbeats
                        # (sleep/resume, transient SQLite contention). Never
                        # declare it dead while its recorded OS process is
                        # still alive with the same creation timestamp.
                        if not process_is_alive(
                            row["worker_pid"],
                            row["worker_process_start_time"],
                        ):
                            reason = "WORKER_LEASE_EXPIRED"
                    elif expires is None:
                        updated = _dt(row["updated_at"])
                        if updated is not None and (now - updated).total_seconds() > max_queued_age_seconds:
                            reason = "WORKER_LEASE_MISSING"
                else:
                    created = _dt(row["created_at"])
                    if created is not None and (now - created).total_seconds() > max_queued_age_seconds:
                        reason = "WORKER_NOT_STARTED"
                if reason is None:
                    continue
                cursor = connection.execute(
                    """UPDATE jobs
                       SET state = ?, stage = 'interrupted', updated_at = ?, finished_at = ?,
                           error_code = ?, error_message = ?, next_poll_ms = NULL
                       WHERE id = ? AND state = ?""",
                    (
                        JobState.INTERRUPTED.value,
                        _iso(now),
                        _iso(now),
                        reason,
                        "The job worker lease expired or its worker never started.",
                        row["id"],
                        state.value,
                    ),
                )
                if cursor.rowcount == 1:
                    recovered.append(row["id"])
                    _set_design_effects(connection, row["id"], active=False)
                    self._event(
                        connection,
                        row["id"],
                        JobState.INTERRUPTED,
                        "interrupted",
                        "Worker lease expired or worker never started",
                        {"reason": reason},
                    )
        return recovered

    def terminal_jobs_before(self, cutoff: datetime) -> list[JobRecord]:
        rows = []
        placeholders = ",".join("?" for _ in TERMINAL_STATES)
        with self._connect() as connection:
            records = connection.execute(
                f"SELECT * FROM jobs WHERE state IN ({placeholders})",
                tuple(state.value for state in TERMINAL_STATES),
            ).fetchall()
            protected = {
                row["parent_job_id"]
                for row in connection.execute(
                    "SELECT DISTINCT parent_job_id FROM jobs WHERE parent_job_id IS NOT NULL"
                ).fetchall()
            }
            if _has_active_column(connection, "design_links"):
                protected.update(
                    row["job_id"]
                    for row in connection.execute(
                        "SELECT DISTINCT job_id FROM design_links WHERE job_id IS NOT NULL AND active = 1"
                    ).fetchall()
                )
        for row in records:
            # Retain lineage parents and job rows still referenced by active
            # design provenance; otherwise cleanup breaks live references.
            if row["id"] in protected:
                continue
            finished = _dt(row["finished_at"] or row["updated_at"])
            if finished is not None and finished < cutoff:
                rows.append(self._record(row))
        return rows

    def delete_jobs(self, job_ids: list[str]) -> int:
        if not job_ids:
            return 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if _has_active_column(connection, "design_links"):
                placeholders = ",".join("?" for _ in job_ids)
                connection.execute(
                    f"UPDATE design_links SET active = 0 WHERE job_id IN ({placeholders})",
                    tuple(job_ids),
                )
            deleted = 0
            for job_id in job_ids:
                deleted += connection.execute(
                    "DELETE FROM jobs WHERE id = ?",
                    (job_id,),
                ).rowcount
            return deleted

    def referenced_artifact_paths(self) -> set[str]:
        with self._connect() as connection:
            rows = connection.execute("SELECT DISTINCT path FROM job_artifacts").fetchall()
        return {row["path"] for row in rows}

    def attach_artifact(self, job_id: str, ref: ArtifactRef) -> None:
        with self._connect() as connection:
            if connection.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
                raise JobNotFoundError(f"job not found: {job_id}")
            connection.execute(
                """INSERT OR IGNORE INTO job_artifacts
                   (job_id, sha256, role, path, size_bytes, media_type, original_name, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id,
                    ref.sha256,
                    ref.role,
                    ref.path,
                    ref.size_bytes,
                    ref.media_type,
                    ref.original_name,
                    _iso(utc_now()),
                ),
            )

    def artifacts(self, job_id: str) -> list[ArtifactRef]:
        self.require_job(job_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM job_artifacts WHERE job_id = ? ORDER BY created_at, role", (job_id,)
            ).fetchall()
        return [
            ArtifactRef(
                role=row["role"],
                path=row["path"],
                sha256=row["sha256"],
                size_bytes=row["size_bytes"],
                media_type=row["media_type"],
                original_name=row["original_name"],
            )
            for row in rows
        ]


class SqliteStorageDiagnostics:
    """Read-only SQLite health probe used before a full runtime exists."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    def inspect(self) -> dict[str, Any]:
        try:
            connection = sqlite3.connect(self.db_path, timeout=5.0)
            try:
                job_count = int(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
            finally:
                connection.close()
        except (sqlite3.Error, OSError) as exc:
            return {"ok": False, "job_count": 0, "error": str(exc)}
        return {"ok": True, "job_count": job_count, "error": None}
