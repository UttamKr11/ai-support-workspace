import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt

from app.core.config import get_settings


PASSWORD_ITERATIONS = 600_000
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
TENANT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_DUMMY_SALT = b"agentic-rag-dummy-salt"

settings = get_settings()


@dataclass(frozen=True)
class User:
    id: str
    username: str
    tenant_id: str
    workspace_ids: tuple[str, ...]
    is_admin: bool
    is_active: bool

    def public_data(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "tenant_id": self.tenant_id,
            "workspace_ids": list(self.workspace_ids),
            "is_admin": self.is_admin,
            "is_active": self.is_active,
        }


class DuplicateUsernameError(ValueError):
    pass


def _connect() -> sqlite3.Connection:
    Path(settings.auth_db_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(settings.auth_db_path, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def _encode_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        PASSWORD_ITERATIONS,
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, rounds, salt_text, digest_text = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        expected = base64.urlsafe_b64decode(digest_text.encode("ascii"))
        salt = base64.urlsafe_b64decode(salt_text.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(rounds))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _to_user(row: sqlite3.Row | None) -> User | None:
    if row is None:
        return None
    return User(
        id=row["id"],
        username=row["username"],
        tenant_id=row["tenant_id"],
        workspace_ids=tuple(json.loads(row["workspace_ids_json"])),
        is_admin=bool(row["is_admin"]),
        is_active=bool(row["is_active"]),
    )


def initialize_auth_db() -> None:
    with closing(_connect()) as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                workspace_ids_json TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )"""
        )
        connection.commit()

    username = settings.bootstrap_admin_username.strip()
    password = settings.bootstrap_admin_password
    if bool(username) != bool(password):
        raise RuntimeError("Set both BOOTSTRAP_ADMIN_USERNAME and BOOTSTRAP_ADMIN_PASSWORD")
    if not username:
        return
    if len(settings.auth_jwt_secret) < 32:
        raise RuntimeError("AUTH_JWT_SECRET must contain at least 32 characters")
    if not USERNAME_PATTERN.fullmatch(username):
        raise RuntimeError("BOOTSTRAP_ADMIN_USERNAME must be 3-64 letters, digits, dots, underscores, or hyphens")
    if len(password) < 12:
        raise RuntimeError("BOOTSTRAP_ADMIN_PASSWORD must contain at least 12 characters")

    with closing(_connect()) as connection:
        admins = connection.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1").fetchone()[0]
        if admins == 0:
            connection.execute(
                """INSERT INTO users
                (id, username, password_hash, tenant_id, workspace_ids_json, is_admin, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, 1, ?)""",
                (
                    uuid.uuid4().hex,
                    username,
                    _encode_password(password),
                    "default",
                    "[]",
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.commit()


def auth_is_ready() -> bool:
    if len(settings.auth_jwt_secret) < 32:
        return False
    with closing(_connect()) as connection:
        count = connection.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND is_active = 1").fetchone()[0]
    return count > 0


def authenticate_user(username: str, password: str) -> User | None:
    normalized_username = username.strip().lower()
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ?",
            (normalized_username,),
        ).fetchone()
    user = _to_user(row)
    if user is None:
        hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), _DUMMY_SALT, PASSWORD_ITERATIONS)
        return None
    if not user.is_active or not _verify_password(password, row["password_hash"]):
        return None
    return user


def create_access_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": user.id,
        "iss": settings.auth_jwt_issuer,
        "iat": now,
        "exp": now + timedelta(minutes=settings.auth_token_ttl_minutes),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, settings.auth_jwt_secret, algorithm="HS256")


def user_from_access_token(token: str) -> User | None:
    try:
        claims = jwt.decode(
            token,
            settings.auth_jwt_secret,
            algorithms=["HS256"],
            issuer=settings.auth_jwt_issuer,
            options={"require": ["exp", "iat", "iss", "sub", "jti"]},
        )
    except jwt.PyJWTError:
        return None
    return get_user(claims["sub"])


def get_user(user_id: str) -> User | None:
    with closing(_connect()) as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    user = _to_user(row)
    return user if user and user.is_active else None


def create_user(
    username: str,
    password: str,
    tenant_id: str,
    workspace_ids: list[str],
) -> User:
    normalized_username = username.strip().lower()
    if not USERNAME_PATTERN.fullmatch(normalized_username):
        raise ValueError("Username must be 3-64 letters, digits, dots, underscores, or hyphens")
    if len(password) < 12 or len(password) > 256:
        raise ValueError("Password must contain 12-256 characters")
    if not TENANT_PATTERN.fullmatch(tenant_id):
        raise ValueError("Tenant ID must be 1-63 lowercase letters, digits, or hyphens")
    user_id = uuid.uuid4().hex
    try:
        with closing(_connect()) as connection:
            connection.execute(
                """INSERT INTO users
                (id, username, password_hash, tenant_id, workspace_ids_json, is_admin, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 0, 1, ?)""",
                (
                    user_id,
                    normalized_username,
                    _encode_password(password),
                    tenant_id,
                    json.dumps(sorted(set(workspace_ids))),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.commit()
    except sqlite3.IntegrityError as exc:
        raise DuplicateUsernameError("Username already exists") from exc
    user = get_user(user_id)
    if user is None:
        raise RuntimeError("User was created but could not be loaded")
    return user


def list_users() -> list[User]:
    with closing(_connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM users ORDER BY username COLLATE NOCASE"
        ).fetchall()
    users = [_to_user(row) for row in rows]
    return [user for user in users if user is not None]


def update_user(
    user_id: str,
    workspace_ids: list[str] | None = None,
    is_active: bool | None = None,
) -> User | None:
    updates = []
    values: list[object] = []
    if workspace_ids is not None:
        updates.append("workspace_ids_json = ?")
        values.append(json.dumps(sorted(set(workspace_ids))))
    if is_active is not None:
        updates.append("is_active = ?")
        values.append(int(is_active))
    if updates:
        values.append(user_id)
        with closing(_connect()) as connection:
            connection.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", values)
            connection.commit()
    with closing(_connect()) as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _to_user(row)
