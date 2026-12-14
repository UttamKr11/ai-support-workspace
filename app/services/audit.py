import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from app.core.config import get_settings

settings = get_settings()

def init_db() -> None:
    Path(settings.audit_db_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings.audit_db_path)) as con:
        con.execute(
            """CREATE TABLE IF NOT EXISTS query_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                question TEXT NOT NULL,
                source_used TEXT NOT NULL,
                trace_json TEXT NOT NULL,
                user_id TEXT,
                tenant_id TEXT,
                workspace_id TEXT,
                policy_version TEXT
            )"""
        )
        columns = {row[1] for row in con.execute("PRAGMA table_info(query_audit)")}
        for column in ("user_id", "tenant_id", "workspace_id", "policy_version"):
            if column not in columns:
                con.execute(f"ALTER TABLE query_audit ADD COLUMN {column} TEXT")
        con.commit()


def write_audit(
    question: str,
    source_used: str,
    trace: list[str],
    user_id: str | None = None,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
    policy_version: str | None = None,
) -> None:
    with closing(sqlite3.connect(settings.audit_db_path)) as con:
        con.execute(
            """INSERT INTO query_audit
            (created_at, question, source_used, trace_json, user_id, tenant_id, workspace_id, policy_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                datetime.now(timezone.utc).isoformat(),
                question,
                source_used,
                json.dumps(trace),
                user_id,
                tenant_id,
                workspace_id,
                policy_version,
            ),
        )
        con.commit()
