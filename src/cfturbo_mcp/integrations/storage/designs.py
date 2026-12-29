"""SQLite persistence for immutable design objects and their ancestry."""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from cfturbo_mcp.modules.designs.models import DesignLinkRecord, DesignRecord
from cfturbo_mcp.shared.artifacts import ArtifactRef
from cfturbo_mcp.shared.errors import DesignNotFoundError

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
    changes_json TEXT,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_designs_parent ON designs(parent_design_id, created_at);
DROP INDEX IF EXISTS idx_designs_created_by_job;
-- A candidate-evaluation job may create one child Design per successful point.
CREATE INDEX IF NOT EXISTS idx_designs_created_by_job ON designs(created_by_job_id);
CREATE TABLE IF NOT EXISTS design_links (
    link_id INTEGER PRIMARY KEY AUTOINCREMENT,
    design_id TEXT NOT NULL REFERENCES designs(id),
    kind TEXT NOT NULL,
    job_id TEXT,
    artifact_sha256 TEXT,
    created_at TEXT NOT NULL,
    details_json TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_design_links_design ON design_links(design_id, link_id);
DROP INDEX IF EXISTS idx_design_links_job;
CREATE UNIQUE INDEX IF NOT EXISTS idx_design_links_job_effect
    ON design_links(job_id, design_id, kind, artifact_sha256) WHERE job_id IS NOT NULL;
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
            for table in ("designs", "design_links"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()}
                if "active" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN active INTEGER NOT NULL DEFAULT 1")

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

    def insert(self, record: DesignRecord, *, active: bool = True) -> DesignRecord:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO designs
                    (id, parent_design_id, label, note, origin, artifact_json, version,
                     created_at, created_by_job_id, changes_json, active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    int(active),
                ),
            )
        return record

    def get(self, design_id: str) -> DesignRecord | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM designs WHERE id = ? AND active = 1", (design_id,)).fetchone()
        return self._record(row) if row is not None else None

    def require(self, design_id: str) -> DesignRecord:
        record = self.get(design_id)
        if record is None:
            raise DesignNotFoundError(f"design not found: {design_id}")
        return record

    def children(self, design_id: str) -> list[DesignRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM designs WHERE parent_design_id = ? AND active = 1 ORDER BY created_at, id",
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
            row = connection.execute(
                "SELECT * FROM designs WHERE created_by_job_id = ? AND active = 1", (job_id,)
            ).fetchone()
        return self._record(row) if row is not None else None

    def list_by_job(self, job_id: str) -> list[DesignRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM designs WHERE created_by_job_id = ? AND active = 1 ORDER BY created_at, id",
                (job_id,),
            ).fetchall()
        return [self._record(row) for row in rows]

    def delete_by_job(self, job_id: str) -> int:
        """Hide provisional effects without deleting rows that children may reference."""
        with self._connect() as connection:
            connection.execute("UPDATE design_links SET active = 0 WHERE job_id = ? AND active = 1", (job_id,))
            cursor = connection.execute(
                "UPDATE designs SET active = 0 WHERE created_by_job_id = ? AND active = 1", (job_id,)
            )
            return int(cursor.rowcount or 0)

    @staticmethod
    def _link_record(row: sqlite3.Row) -> DesignLinkRecord:
        return DesignLinkRecord(
            link_id=int(row["link_id"]),
            design_id=row["design_id"],
            kind=row["kind"],
            job_id=row["job_id"],
            artifact_sha256=row["artifact_sha256"],
            created_at=row["created_at"],
            details=json.loads(row["details_json"]),
        )

    def insert_link(self, record: DesignLinkRecord, *, active: bool = True) -> DesignLinkRecord:
        with self._connect() as connection:
            if record.job_id is not None:
                existing = connection.execute(
                    """SELECT * FROM design_links
                       WHERE job_id = ? AND design_id = ? AND kind = ?
                         AND artifact_sha256 IS ? AND active = 1""",
                    (record.job_id, record.design_id, record.kind, record.artifact_sha256),
                ).fetchone()
                if existing is not None:
                    return self._link_record(existing)
            cursor = connection.execute(
                """
                INSERT INTO design_links
                    (design_id, kind, job_id, artifact_sha256, created_at, details_json, active)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.design_id,
                    record.kind,
                    record.job_id,
                    record.artifact_sha256,
                    record.created_at.isoformat(),
                    json.dumps(record.details, ensure_ascii=False),
                    int(active),
                ),
            )
            row = connection.execute("SELECT * FROM design_links WHERE link_id = ?", (cursor.lastrowid,)).fetchone()
        assert row is not None
        return self._link_record(row)

    def links(self, design_id: str) -> list[DesignLinkRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM design_links WHERE design_id = ? AND active = 1 ORDER BY link_id",
                (design_id,),
            ).fetchall()
        return [self._link_record(row) for row in rows]

    def count(self) -> int:
        with self._connect() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM designs WHERE active = 1").fetchone()[0])

    def referenced_artifact_paths(self) -> set[str]:
        with self._connect() as connection:
            rows = connection.execute("SELECT artifact_json FROM designs WHERE active = 1").fetchall()
        paths: set[str] = set()
        for row in rows:
            paths.add(ArtifactRef.model_validate_json(row["artifact_json"]).path)
        return paths
