import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from app.api.routes import router
from app.core.config import get_settings
from app.core.workspaces import get_workspaces
from app.services import audit, auth


def workspace_profile(workspace_id: str, display_name: str) -> dict:
    return {
        "id": workspace_id,
        "display_name": display_name,
        "description": f"Help for {display_name}",
        "assistant_role": f"a {display_name} assistant",
        "system_guidance": f"Use approved {display_name} information",
        "answer_style": "Be clear and cite the source.",
        "escalation_message": f"Contact {display_name}.",
        "sample_questions": [f"How can I get {display_name} help?"],
    }


class AuthApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        profiles_path = root / "workspaces.json"
        profiles_path.write_text(
            json.dumps(
                {
                    "workspaces": [
                        workspace_profile("it", "IT Support"),
                        workspace_profile("hr", "HR"),
                    ]
                }
            ),
            encoding="utf-8",
        )
        self.settings = get_settings()
        self.patches = [
            patch.object(auth, "PASSWORD_ITERATIONS", 10_000),
            patch.object(self.settings, "auth_db_path", str(root / "auth.db")),
            patch.object(self.settings, "audit_db_path", str(root / "audit.db")),
            patch.object(self.settings, "upload_dir", str(root / "uploads")),
            patch.object(self.settings, "workspace_profiles_path", str(profiles_path)),
            patch.object(self.settings, "auth_jwt_secret", "test-secret-value-that-is-at-least-32-bytes"),
            patch.object(self.settings, "auth_jwt_issuer", "test-issuer"),
            patch.object(self.settings, "auth_token_ttl_minutes", 10),
            patch.object(self.settings, "auth_cookie_secure", False),
            patch.object(self.settings, "bootstrap_admin_username", "admin"),
            patch.object(self.settings, "bootstrap_admin_password", "VeryStrong-Admin-Password-123"),
        ]
        for item in self.patches:
            item.start()

        get_workspaces.cache_clear()
        audit.init_db()
        auth.initialize_auth_db()
        application = FastAPI()
        application.include_router(router)
        self.client = TestClient(application)

    def tearDown(self):
        self.client.close()
        get_workspaces.cache_clear()
        for item in reversed(self.patches):
            item.stop()
        self.temp_dir.cleanup()

    def login(self, username: str, password: str):
        return self.client.post(
            "/api/auth/login",
            json={"username": username, "password": password},
        )

    def test_workspace_membership_is_enforced_and_audited(self):
        bad_login = self.login("admin", "incorrect-password")
        self.assertEqual(bad_login.status_code, 401)

        admin_login = self.login("admin", "VeryStrong-Admin-Password-123")
        self.assertEqual(admin_login.status_code, 200)
        self.assertIn("httponly", admin_login.headers["set-cookie"].lower())

        created = self.client.post(
            "/api/admin/users",
            json={
                "username": "alice",
                "password": "VeryStrong-Alice-Password-123",
                "workspace_ids": ["it"],
            },
        )
        self.assertEqual(created.status_code, 201)
        user_id = created.json()["user"]["id"]

        self.assertEqual(self.client.get("/api/workspaces").status_code, 200)
        user_login = self.login("alice", "VeryStrong-Alice-Password-123")
        self.assertEqual(user_login.status_code, 200)
        self.assertEqual(
            [item["id"] for item in self.client.get("/api/workspaces").json()["items"]],
            ["it"],
        )

        denied = self.client.post(
            "/api/chat",
            json={"question": "Can I see HR information?", "workspace_id": "hr"},
        )
        self.assertEqual(denied.status_code, 403)

        with patch(
            "app.api.routes.ask",
            return_value={
                "answer": "Follow the IT handbook.",
                "source_used": "private_kb",
                "trace": ["retrieved"],
                "citations": [],
                "current_query": "IT handbook",
            },
        ):
            allowed = self.client.post(
                "/api/chat",
                json={"question": "How do I connect to VPN?", "workspace_id": "it"},
            )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["workspace"]["id"], "it")

        admin_login = self.login("admin", "VeryStrong-Admin-Password-123")
        self.assertEqual(admin_login.status_code, 200)
        membership_update = self.client.patch(
            f"/api/admin/users/{user_id}",
            json={"workspace_ids": ["it", "hr"]},
        )
        self.assertEqual(membership_update.status_code, 200)
        user_login = self.login("alice", "VeryStrong-Alice-Password-123")
        user_cookie = user_login.cookies.get("access_token")
        self.assertEqual(
            [item["id"] for item in self.client.get("/api/workspaces").json()["items"]],
            ["hr", "it"],
        )
        with patch(
            "app.api.routes.ask",
            return_value={
                "answer": "Follow the HR policy.",
                "source_used": "private_kb",
                "trace": ["retrieved"],
                "citations": [],
                "current_query": "HR policy",
            },
        ):
            newly_allowed = self.client.post(
                "/api/chat",
                json={"question": "How do I request leave?", "workspace_id": "hr"},
            )
        self.assertEqual(newly_allowed.status_code, 200)

        admin_login = self.login("admin", "VeryStrong-Admin-Password-123")
        self.assertEqual(admin_login.status_code, 200)
        disabled = self.client.patch(
            f"/api/admin/users/{user_id}",
            json={"is_active": False},
        )
        self.assertEqual(disabled.status_code, 200)

        revoked = self.client.get(
            "/api/auth/me",
            headers={"Cookie": f"access_token={user_cookie}"},
        )
        self.assertEqual(revoked.status_code, 401)

        import sqlite3

        with closing(sqlite3.connect(self.settings.audit_db_path)) as connection:
            rows = connection.execute(
                "SELECT user_id, tenant_id, workspace_id, policy_version FROM query_audit ORDER BY id"
            ).fetchall()
        self.assertEqual(
            rows,
            [
                (user_id, "default", "it", "unversioned"),
                (user_id, "default", "hr", "unversioned"),
            ],
        )

    def test_only_admins_can_upload_workspace_documents(self):
        self.assertEqual(self.login("admin", "VeryStrong-Admin-Password-123").status_code, 200)
        created = self.client.post(
            "/api/admin/users",
            json={
                "username": "alice",
                "password": "VeryStrong-Alice-Password-123",
                "workspace_ids": ["it"],
            },
        )
        self.assertEqual(created.status_code, 201)

        self.assertEqual(self.login("alice", "VeryStrong-Alice-Password-123").status_code, 200)
        denied = self.client.post(
            "/api/workspaces/it/documents",
            files={"file": ("policy.txt", b"Approved policy", "text/plain")},
        )
        self.assertEqual(denied.status_code, 403)

        self.assertEqual(self.login("admin", "VeryStrong-Admin-Password-123").status_code, 200)
        document = Document(page_content="Approved policy", metadata={})
        with (
            patch("app.api.routes.load_file", return_value=[document]),
            patch("app.api.routes.chunk_documents", return_value=[document]),
            patch("app.api.routes.add_documents", return_value=["vector-id"]),
        ):
            allowed = self.client.post(
                "/api/workspaces/it/documents",
                files={"file": ("policy.txt", b"Approved policy", "text/plain")},
            )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["workspace_id"], "it")


if __name__ == "__main__":
    unittest.main()
