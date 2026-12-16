"""SQLite persistence for immutable design objects and their ancestry."""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from cfturbo_mcp.domain.artifacts import ArtifactRef
from cfturbo_mcp.domain.designs import DesignRecord
from cfturbo_mcp.domain.errors import DesignNotFoundError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS designs (
    id TEXT PRIMARY KEY,
    parent_design_id TEXT REFERENCES designs(id),
    label TEXT NOT NULL,
    note TEXT,
    origin TEXT NOT NULL,
    artifact_json TEXT NOT NULL,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by_job_id TEXT,
    changes_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_designs_parent ON designs(parent_design_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_designs_created_by_job
    ON designs(created_by_job_id) WHERE created_by_job_id IS NOT NULL;
"""


class SqliteDesignStore:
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

    @staticmethod
    def _record(row: sqlite3.Row) -> DesignRecord:
        artifact = ArtifactRef.model_validate_json(row["artifact_json"])
        changes = json.loads(row["changes_json"]) if row["changes_json"] else None
        return DesignRecord(
            id=row["id"],
            parent_design_id=row["parent_design_id"],
            label=row["label"],
            note=row["note"],
            origin=row["origin"],
            artifact=artifact,
            version=row["version"],
            created_at=row["created_at"],
            created_by_job_id=row["created_by_job_id"],
            changes=changes,
        )

    def new_id(self) -> str:
        return f"dsg_{secrets.token_hex(8)}"

    def insert(self, record: DesignRecord) -> DesignRecord:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO designs
                    (id, parent_design_id, label, note, origin, artifact_json, version,
                     created_at, created_by_job_id, changes_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.parent_design_id,
                    record.label,
                    record.note,
                    record.origin,
                    record.artifact.model_dump_json(),
                    record.version,
                    record.created_at.isoformat(),
                    record.created_by_job_id,
                    json.dumps(record.changes, ensure_ascii=False) if record.changes is not None else None,
                ),
            )
        return record

    def get(self, design_id: str) -> DesignRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM designs WHERE id = ?", (design_id,)).fetchone()
        return self._record(row) if row is not None else None

    def require(self, design_id: str) -> DesignRecord:
        record = self.get(design_id)
        if record is None:
            raise DesignNotFoundError(f"design not found: {design_id}")
        return record

    def children(self, design_id: str) -> list[DesignRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM designs WHERE parent_design_id = ? ORDER BY created_at, id",
                (design_id,),
            ).fetchall()
        return [self._record(row) for row in rows]

    def ancestors(self, record: DesignRecord) -> list[DesignRecord]:
        lineage: list[DesignRecord] = []
        seen: set[str] = set()
        parent_id = record.parent_design_id
        while parent_id is not None:
            if parent_id in seen:
                raise RuntimeError(f"design lineage cycle at {parent_id}")
            seen.add(parent_id)
            parent = self.require(parent_id)
            lineage.append(parent)
            parent_id = parent.parent_design_id
        lineage.reverse()
        return lineage

    def get_by_job(self, job_id: str) -> DesignRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM designs WHERE created_by_job_id = ?", (job_id,)).fetchone()
        return self._record(row) if row is not None else None

    def delete_by_job(self, job_id: str) -> int:
        """Remove a provisional child when its creating job did not succeed."""
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM designs WHERE created_by_job_id = ?", (job_id,))
            return int(cursor.rowcount or 0)

    def count(self) -> int:
        with self._connect() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM designs").fetchone()[0])

    def referenced_artifact_paths(self) -> set[str]:
        with self._connect() as connection:
            rows = connection.execute("SELECT artifact_json FROM designs").fetchall()
        paths: set[str] = set()
        for row in rows:
            paths.add(ArtifactRef.model_validate_json(row["artifact_json"]).path)
        return paths
