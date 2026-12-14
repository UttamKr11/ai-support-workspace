from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    app_name: str = "Support Workspaces Agentic RAG"
    app_env: str = "development"
    openai_api_key: str = ""
    pinecone_api_key: str = ""
    pinecone_index_name: str = "it-support-rag"
    embedding_model: str = "text-embedding-3-small"
    openai_model: str = "gpt-4o-mini"
    top_k: int = 4
    auth_jwt_secret: str = ""
    auth_jwt_issuer: str = "it-support-agentic-rag"
    auth_token_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    auth_cookie_secure: bool = False
    bootstrap_admin_username: str = ""
    bootstrap_admin_password: str = ""
    audit_db_path: str = str(BASE_DIR / "data" / "audit.db")
    auth_db_path: str = str(BASE_DIR / "data" / "auth.db")
    upload_dir: str = str(BASE_DIR / "uploads")
    sample_kb_dir: str = str(BASE_DIR / "data" / "sample_kb")
    workspace_profiles_path: str = str(BASE_DIR / "data" / "workspaces.json")
    max_upload_bytes: int = Field(default=15 * 1024 * 1024, ge=1)

    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")




@lru_cache
def get_settings() -> Settings:
    return Settings()