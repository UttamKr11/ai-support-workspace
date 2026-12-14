# Support Workspaces Agentic RAG

A configurable support assistant built with FastAPI, LangGraph, OpenAI, and Pinecone. It can serve separate support workspaces (for example IT, HR, or returns) with workspace-specific guidance and knowledge. This checkout includes an IT Support workspace; add more profiles and their approved documents to enable additional domains.

Each user is authenticated with a short-lived JWT and can access only assigned workspaces. Users assigned to the same tenant and workspace share its indexed knowledge; retrieval is filtered by both tenant and workspace so results do not cross those boundaries.

## Features

- Workspace-specific prompts, examples, and escalation text in `data/workspaces.json`.
- Answers are grounded only in the selected workspace's knowledge base; unrelated and unsupported questions are declined.
- Casual messages receive a brief workspace-specific redirect rather than a free-form general answer.
- JWT login using local accounts; the first administrator is bootstrapped from environment variables.
- Admin-managed accounts and workspace memberships; public registration is disabled.
- Admin-only PDF, TXT, Markdown, and DOCX ingestion scoped to the selected tenant and workspace.
- SQLite audit rows include user, tenant, and workspace attribution.
- Pinecone index dimension mismatches fail safely rather than deleting an existing index.

## Workflow

```mermaid
flowchart TD
    User[User] --> Login[Sign in]
    Login --> Workspace[Select authorized workspace]
    Workspace --> Question[Submit question]
    Question --> Router{Route question}

    Router -->|Casual message| Casual[Brief workspace greeting]
    Router -->|Unrelated or ambiguous| Refuse[Decline out-of-scope question]
    Router -->|Workspace support question| Retrieve[Retrieve workspace knowledge]

    Retrieve --> Pinecone[(Pinecone)]
    Pinecone --> Grade{Check scope and evidence}
    Grade -->|Out of scope| Refuse
    Grade -->|Relevant, but unsupported| Escalate[Return workspace escalation message]
    Grade -->|Relevant and supported| Generate[Generate answer from approved evidence]

    Casual --> Reply[Return response]
    Refuse --> Reply
    Escalate --> Reply
    Generate --> Reply
    Reply --> User

    Admin[Administrator] --> Upload[Upload approved document]
    Upload --> Parse[Parse and chunk document]
    Parse --> Index[Index in workspace namespace]
    Index -. workspace namespace and tenant metadata .-> Pinecone
```

## Requirements

- Python 3.11 or later.
- OpenAI API key for chat completions and embeddings.
- Pinecone API key and index for vector search.

## Setup

Create and activate a virtual environment:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

On macOS or Linux:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Create a `.env` file in the project root:

```dotenv
OPENAI_API_KEY=your-openai-api-key
PINECONE_API_KEY=your-pinecone-api-key
PINECONE_INDEX_NAME=it-support-rag

# Generate a random secret with at least 32 characters.
AUTH_JWT_SECRET=replace-with-a-random-secret-at-least-32-characters
AUTH_JWT_ISSUER=it-support-agentic-rag
AUTH_TOKEN_TTL_MINUTES=30
AUTH_COOKIE_SECURE=false
BOOTSTRAP_ADMIN_USERNAME=admin
BOOTSTRAP_ADMIN_PASSWORD=admin
```

Generate a signing secret locally with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Never commit `.env` or share its secrets. `AUTH_COOKIE_SECURE=false` is for local HTTP development; set it to `true` when the app is served over HTTPS. On first startup, the application creates the bootstrap administrator if the database does not already contain one. Changing the bootstrap environment values later does not reset an existing account's password.

## Run locally

```bash
python run.py
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080). API documentation is at [http://127.0.0.1:8080/docs](http://127.0.0.1:8080/docs).

Sign in with the bootstrap administrator account. Use **Manage Users** to create accounts and assign workspace memberships. There is no public signup route. The administrator has access to all configured workspaces; other users are limited to their assigned workspaces.

JWTs are stored in an HttpOnly, SameSite=Strict cookie. Tokens expire after `AUTH_TOKEN_TTL_MINUTES`; disabling a user invalidates their sessions on the next request. API clients should retain the cookie returned by the login endpoint.

## Workspace configuration

Workspace profiles live in `data/workspaces.json`. Each profile contains:

- `id` and `display_name` used to select and identify the workspace.
- `description`, `assistant_role`, `system_guidance`, and `answer_style` for the workflow.
- `escalation_message` for unsupported or insufficiently evidenced questions.
- `policy_version`, `effective_from`, and `classification` labels added to indexed chunk metadata and audit events.
- `sample_questions` shown in the UI.

Each workspace ID is used as the Pinecone namespace for both document indexing and retrieval. Existing vectors in the former `PINECONE_NAMESPACE` must be re-indexed into their workspace namespace before they can be retrieved. Tenant metadata filters remain active within each namespace.

The assistant answers only when retrieved evidence directly supports the question. It declines unrelated questions and uses the workspace's escalation message when approved knowledge is insufficient; public web search is not used to fill knowledge gaps.

Add a profile for HR, returns, or another support area, then add its approved documents and assign users through **Manage Users**.

Example profile:

```json
{
  "id": "returns",
  "display_name": "Returns and refunds",
  "description": "Approved return, refund, and exchange guidance.",
  "assistant_role": "a returns support assistant",
  "system_guidance": "Answer from the approved returns policy. Do not promise eligibility.",
  "answer_style": "Give concise steps and cite the policy source.",
  "escalation_message": "Contact the returns team to review this case.",
  "policy_version": "v1",
  "effective_from": "2026-01-01",
  "classification": "internal",
  "sample_questions": ["What is the return window?"]
}
```

The application validates workspace profiles at startup. Profile IDs must be unique lowercase identifiers.

The included implementation authorizes users at the workspace level. A user assigned to a workspace can retrieve all documents indexed for that tenant/workspace. `classification` is recorded as metadata but is not a document-level permission check; do not ingest employee-specific HR records or other restricted documents until document/role-level authorization is implemented.

## Index knowledge

Index the included IT sample documents:

```bash
python ingest_sample_kb.py
```

This adds vectors with `tenant_id=default`, `workspace_id=it`, and the active workspace policy metadata. Existing Pinecone vectors that predate workspace metadata are excluded by the new retrieval filters. Re-index approved documents with the updated ingestion path before expecting them to appear in answers.

The web UI supports uploads for PDF, TXT, Markdown, and DOCX. Only administrators can upload documents; this restriction is enforced in both the UI and API. Documents are indexed with server-derived tenant/workspace metadata. The configured maximum upload size is 15 MiB.

## API

All routes use the `/api` prefix.

### Authentication

```http
POST /api/auth/login
Content-Type: application/json

{"username": "admin", "password": "your-password"}
```

On success, the response sets the HttpOnly JWT cookie. A command-line client can retain it in a cookie jar:

```bash
curl -c cookies.txt -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"your-password"}' \
  http://127.0.0.1:8080/api/auth/login

curl -b cookies.txt -H "Content-Type: application/json" \
  -d '{"question":"How do I connect to the company VPN?","workspace_id":"it"}' \
  http://127.0.0.1:8080/api/chat
```

Other auth endpoints:

- `POST /api/auth/logout` clears the browser cookie.
- `GET /api/auth/me` returns the authenticated user.
- `GET /api/workspaces` lists workspaces the current user may access.

### Chat

```http
POST /api/chat
Content-Type: application/json

{
  "question": "How do I connect to the company VPN?",
  "workspace_id": "it"
}
```

The browser UI uses the HttpOnly cookie instead of storing the token in JavaScript. Responses include the answer, source, trace, citations, original query, and selected workspace.

### Upload a document

```http
POST /api/workspaces/{workspace_id}/documents
Content-Type: multipart/form-data
```

Upload the file field `file` as an administrator. The server attaches workspace, tenant, document, and uploader metadata before indexing.

### Administer users

- `GET /api/admin/users` lists users.
- `POST /api/admin/users` creates a user in the administrator's tenant and assigns workspace memberships.
- `PATCH /api/admin/users/{user_id}` changes workspace membership and/or disables an account.

Only the bootstrap administrator can call these routes. Administrators cannot create new administrator accounts through the API.

### Health

```http
GET /api/health
```

## Configuration reference

Settings can be provided as environment variables or in the root `.env` file.

| Variable                   | Default                          | Description                                                              |
| -------------------------- | -------------------------------- | ------------------------------------------------------------------------ |
| `APP_NAME`                 | `Support Workspaces Agentic RAG` | FastAPI application title                                                |
| `APP_ENV`                  | `development`                    | Application environment label                                            |
| `OPENAI_API_KEY`           | Empty                            | OpenAI API key for model calls and embeddings                            |
| `PINECONE_API_KEY`         | Empty                            | Pinecone API key                                                         |
| `PINECONE_INDEX_NAME`      | `it-support-rag`                 | Pinecone index name                                                      |
| `EMBEDDING_MODEL`          | `text-embedding-3-small`         | Embedding model                                                          |
| `OPENAI_MODEL`             | `gpt-4o-mini`                    | Chat model                                                               |
| `TOP_K`                    | `4`                              | Number of chunks retrieved from the scoped workspace                     |
| `AUTH_JWT_SECRET`          | Empty                            | HS256 signing secret; configure a random value of at least 32 characters |
| `AUTH_JWT_ISSUER`          | `it-support-agentic-rag`         | JWT issuer claim                                                         |
| `AUTH_TOKEN_TTL_MINUTES`   | `30`                             | JWT lifetime                                                             |
| `AUTH_COOKIE_SECURE`       | `false`                          | Set `true` when served over HTTPS                                        |
| `BOOTSTRAP_ADMIN_USERNAME` | Empty                            | Username used to create the first administrator                          |
| `BOOTSTRAP_ADMIN_PASSWORD` | Empty                            | Password used to create the first administrator (12+ characters)         |
| `AUDIT_DB_PATH`            | `data/audit.db`                  | SQLite audit database                                                    |
| `AUTH_DB_PATH`             | `data/auth.db`                   | SQLite local user database (ignored by Git and Docker build context)     |
| `UPLOAD_DIR`               | `uploads`                        | Uploaded document directory                                              |
| `SAMPLE_KB_DIR`            | `data/sample_kb`                 | Sample knowledge-base directory                                          |
| `WORKSPACE_PROFILES_PATH`  | `data/workspaces.json`           | Workspace profile configuration                                          |
| `MAX_UPLOAD_BYTES`         | `15728640`                       | Maximum upload size                                                      |

## Docker

Build and run:

```bash
docker build -t support-workspaces-rag .
docker run --rm -p 8080:8080 --env-file .env support-workspaces-rag
```

The container listens on port `8080` by default; `PORT` can override it. Mount persistent storage for `data/`, `uploads/`, and `AUTH_DB_PATH` if user accounts, audit records, and uploaded files must survive container replacement.

## Tests

Run the focused authentication and retrieval tests:

```bash
python -m unittest discover -s tests -v
```

Tests use a temporary SQLite database and mocked LLM/vector operations; indexing real documents and running chat requires valid service credentials.

## Project layout

```text
app/
  api/          Authenticated FastAPI routes and request dependencies
  core/         Settings and workspace profile loading
  rag/          LangGraph workflow, state, and scoped Pinecone vector store
  services/     Local JWT users, document ingestion, and audit logging
data/
  sample_kb/    Example IT handbook and service desk runbook
  workspaces.json  Workspace-specific behavior and UI configuration
  audit.db      SQLite audit database (created/updated at runtime)
  auth.db       SQLite local user database (created at runtime; ignored by Git)
static/         Browser JavaScript and CSS
templates/      Login and support workspace UI
uploads/        Uploaded documents organized by tenant and workspace
tests/          Authentication and retrieval tests
```

## Deployment note

This local account/JWT implementation is a starting point, not a complete internet-facing identity platform. For public deployment, use HTTPS, protect the signing secret, add login rate limiting and account recovery, back up and restrict the SQLite database, define audit retention, and review applicable privacy/security requirements for each workspace.
