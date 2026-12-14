import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.services import audit


class AuditSchemaTests(unittest.TestCase):
    def test_existing_audit_table_is_extended_without_dropping_rows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "audit.db"
            with closing(sqlite3.connect(database_path)) as connection:
                connection.execute(
                    """CREATE TABLE query_audit (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        question TEXT NOT NULL,
                        source_used TEXT NOT NULL,
                        trace_json TEXT NOT NULL
                    )"""
                )
                connection.execute(
                    """INSERT INTO query_audit
                    (created_at, question, source_used, trace_json)
                    VALUES ('2026-01-01T00:00:00+00:00', 'existing', 'private_kb', '[]')"""
                )
                connection.commit()

            with patch.object(audit.settings, "audit_db_path", str(database_path)):
                audit.init_db()

            with closing(sqlite3.connect(database_path)) as connection:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(query_audit)")}
                row = connection.execute(
                    "SELECT question, workspace_id FROM query_audit"
                ).fetchone()

        self.assertTrue({"user_id", "tenant_id", "workspace_id", "policy_version"}.issubset(columns))
        self.assertEqual(row, ("existing", None))


if __name__ == "__main__":
    unittest.main()
