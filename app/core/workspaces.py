import json
import re
from functools import lru_cache
from pathlib import Path
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings


WORKSPACE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class WorkspaceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    display_name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    assistant_role: str = Field(min_length=1, max_length=200)
    system_guidance: str = Field(min_length=1, max_length=4000)
    answer_style: str = Field(min_length=1, max_length=1000)
    escalation_message: str = Field(min_length=1, max_length=500)
    policy_version: str = Field(default="unversioned", min_length=1, max_length=64)
    effective_from: date | None = None
    classification: Literal["public", "internal", "confidential", "restricted"] = "internal"
    sample_questions: list[str] = Field(default_factory=list, max_length=8)

    def public_data(self) -> dict:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "description": self.description,
            "sample_questions": self.sample_questions,
            "policy_version": self.policy_version,
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "classification": self.classification,
        }


@lru_cache(maxsize=1)
def get_workspaces() -> dict[str, WorkspaceProfile]:
    path = Path(get_settings().workspace_profiles_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unable to load workspace profiles from {path}") from exc

    if not isinstance(data, dict) or not isinstance(data.get("workspaces"), list):
        raise RuntimeError(f"Workspace profile file {path} must contain a 'workspaces' list")
    profiles = [WorkspaceProfile.model_validate(item) for item in data["workspaces"]]
    workspace_map = {profile.id: profile for profile in profiles}
    if not workspace_map:
        raise RuntimeError("At least one workspace profile must be configured")
    if len(workspace_map) != len(profiles):
        raise RuntimeError("Workspace profile IDs must be unique")
    return workspace_map


def get_workspace(workspace_id: str) -> WorkspaceProfile | None:
    return get_workspaces().get(workspace_id)
