from pathlib import Path
from app.core.config import get_settings
from app.core.workspaces import get_workspace
from app.services.ingestion import load_file, chunk_documents
from app.rag.vectorstore import add_documents

settings = get_settings()

folder = Path(settings.sample_kb_dir)
files = [p for p in folder.iterdir() if p.is_file()]

all_docs = []

for path in files:
    docs = load_file(path)
    for doc in docs:
        doc.metadata.update({"source": path.name, "document_id": path.stem})
    all_docs.extend(docs)
chunks = chunk_documents(all_docs)
workspace = get_workspace("it")
if workspace is None:
    raise RuntimeError("The sample knowledge-base requires an 'it' workspace profile")
ids = add_documents(
    chunks,
    workspace_id=workspace.id,
    tenant_id="default",
    policy_metadata={
        "policy_version": workspace.policy_version,
        "effective_from": workspace.effective_from.isoformat() if workspace.effective_from else None,
        "classification": workspace.classification,
    },
)
print(f"Indexed {len(files)} files -> {len(chunks)} chunks -> {len(ids)} Pinecone vectors")