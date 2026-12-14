import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.api.dependencies import get_current_user, require_admin
from app.core.config import get_settings
from app.core.workspaces import WorkspaceProfile, get_workspace, get_workspaces
from app.rag.workflow import ask
from app.rag.vectorstore import add_documents
from app.services.auth import (
    DuplicateUsernameError,
    User,
    authenticate_user,
    auth_is_ready,
    create_access_token,
    create_user,
    list_users,
    update_user,
)
from app.services.audit import write_audit
from app.services.ingestion import SUPPORTED, chunk_documents, load_file


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
settings = get_settings()


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=3000)
    workspace_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
    password: str = Field(min_length=12, max_length=256)
    workspace_ids: list[str] = Field(min_length=1, max_length=32)


class UpdateUserRequest(BaseModel):
    workspace_ids: list[str] | None = Field(default=None, min_length=1, max_length=32)
    is_active: bool | None = None


def _workspace_or_404(workspace_id: str) -> WorkspaceProfile:
    workspace = get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return workspace


def _authorize_workspace(user: User, workspace_id: str) -> WorkspaceProfile:
    workspace = _workspace_or_404(workspace_id)
    if not user.is_admin and workspace_id not in user.workspace_ids:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace access denied")
    return workspace


def _validate_workspace_ids(workspace_ids: list[str]) -> list[str]:
    unique_ids = sorted(set(workspace_ids))
    available = get_workspaces()
    unknown = [workspace_id for workspace_id in unique_ids if workspace_id not in available]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown workspace IDs: {', '.join(unknown)}",
        )
    return unique_ids


@router.get("/health")
def health():
    return {"status": "ok", "service": settings.app_name}


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response):
    if not auth_is_ready():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set a JWT secret and bootstrap administrator credentials.",
        )
    user = authenticate_user(payload.username, payload.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = create_access_token(user)
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="strict",
        max_age=settings.auth_token_ttl_minutes * 60,
        path="/",
    )
    return {"user": user.public_data(), "expires_in": settings.auth_token_ttl_minutes * 60}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(key="access_token", path="/", httponly=True, secure=settings.auth_cookie_secure, samesite="strict")
    return {"message": "Logged out"}


@router.get("/auth/me")
def current_user(user: User = Depends(get_current_user)):
    return {"user": user.public_data()}


@router.get("/workspaces")
def workspaces(user: User = Depends(get_current_user)):
    profiles = get_workspaces()
    allowed_ids = set(profiles) if user.is_admin else set(user.workspace_ids)
    return {
        "items": [
            profiles[workspace_id].public_data()
            for workspace_id in sorted(allowed_ids.intersection(profiles))
        ]
    }


@router.get("/admin/users")
def users(_: User = Depends(require_admin)):
    return {"items": [user.public_data() for user in list_users()]}


@router.post("/admin/users", status_code=status.HTTP_201_CREATED)
def add_user(payload: CreateUserRequest, admin: User = Depends(require_admin)):
    workspace_ids = _validate_workspace_ids(payload.workspace_ids)
    try:
        user = create_user(
            payload.username,
            payload.password,
            admin.tenant_id,
            workspace_ids,
        )
    except DuplicateUsernameError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"user": user.public_data()}


@router.patch("/admin/users/{user_id}")
def edit_user(
    user_id: str,
    payload: UpdateUserRequest,
    admin: User = Depends(require_admin),
):
    existing = next((user for user in list_users() if user.id == user_id), None)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if existing.is_admin or existing.id == admin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Administrator accounts cannot be changed here")

    workspace_ids = (
        _validate_workspace_ids(payload.workspace_ids)
        if payload.workspace_ids is not None
        else None
    )
    user = update_user(user_id, workspace_ids=workspace_ids, is_active=payload.is_active)
    return {"user": user.public_data() if user else None}


@router.post("/chat")
def chat(payload: ChatRequest, user: User = Depends(get_current_user)):
    workspace = _authorize_workspace(user, payload.workspace_id)
    try:
        result = ask(payload.question, workspace.model_dump(), user.tenant_id)
        write_audit(
            payload.question,
            result["source_used"],
            result.get("trace", []),
            user_id=user.id,
            tenant_id=user.tenant_id,
            workspace_id=workspace.id,
            policy_version=workspace.policy_version,
        )
    except Exception as exc:
        logger.exception("Chat request failed for workspace %s", workspace.id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Chat request failed") from exc

    return {
        "answer": result["answer"],
        "source_used": result["source_used"],
        "trace": result.get("trace", []),
        "citations": result.get("citations", []),
        "rewritten_query": result.get("current_query", payload.question),
        "workspace": workspace.public_data(),
    }


@router.post("/workspaces/{workspace_id}/documents")
async def ingest(
    workspace_id: str,
    file: UploadFile = File(...),
    user: User = Depends(require_admin),
):
    workspace = _authorize_workspace(user, workspace_id)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Supported file types: {', '.join(sorted(SUPPORTED))}",
        )

    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="File exceeds the upload size limit")
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty")

    original_name = Path((file.filename or "document").replace("\\", "/")).name
    document_id = uuid.uuid4().hex
    upload_dir = Path(settings.upload_dir) / user.tenant_id / workspace.id
    upload_dir.mkdir(parents=True, exist_ok=True)
    destination = upload_dir / f"{document_id}{suffix}"
    destination.write_bytes(content)

    documents = load_file(destination)
    for document in documents:
        document.metadata["source"] = original_name
    chunks = chunk_documents(documents)
    for chunk in chunks:
        chunk.metadata.update(
            {
                "source": original_name,
                "document_id": document_id,
                "uploaded_by": user.id,
            }
        )
    ids = add_documents(
        chunks,
        workspace_id=workspace.id,
        tenant_id=user.tenant_id,
        policy_metadata={
            "policy_version": workspace.policy_version,
            "effective_from": (
                workspace.effective_from.isoformat()
                if workspace.effective_from
                else None
            ),
            "classification": workspace.classification,
        },
    )
    return {
        "message": "Document indexed",
        "file": original_name,
        "workspace_id": workspace.id,
        "chunks": len(chunks),
        "ids_created": len(ids),
    }
