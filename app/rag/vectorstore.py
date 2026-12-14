import time
from pinecone import Pinecone , ServerlessSpec
from langchain_openai import OpenAIEmbeddings
from langchain_pinecone import PineconeVectorStore
from app.core.config import get_settings

settings = get_settings()


_embeddings = None
_vectorstores = {}


EMBEDDING_DIMENSIONS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    "all-minilm-l6-v2": 384,
}



def get_embedding_dimension(model_name: str | None = None) -> int:
    name = (model_name or settings.embedding_model or "").strip()
    if not name:
        raise RuntimeError("Embedding model is not configured")

    normalized = name.lower()
    if normalized in EMBEDDING_DIMENSIONS:
        return EMBEDDING_DIMENSIONS[normalized]
    if "text-embedding-3-small" in normalized:
        return 1536
    if "text-embedding-3-large" in normalized:
        return 3072
    if "text-embedding-ada-002" in normalized:
        return 1536
    if "all-minilm" in normalized:
        return 384

    raise ValueError(
        f"Unsupported embedding model '{model_name or settings.embedding_model}' for Pinecone. "
        "Add the matching dimension to EMBEDDING_DIMENSIONS."
    )



def get_embeddings():
    global _embeddings
    if _embeddings is None:
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is missing")
        _embeddings = OpenAIEmbeddings(
            model=settings.embedding_model,
            api_key=settings.openai_api_key,
        )
    return _embeddings




def ensure_index():
    if not settings.pinecone_api_key:
        raise RuntimeError("PINECONE_API_KEY is missing")

    desired_dimension = get_embedding_dimension()
    pc = Pinecone(api_key=settings.pinecone_api_key)
    names = [x["name"] for x in pc.list_indexes()]

    if settings.pinecone_index_name in names:
        index_info = pc.describe_index(settings.pinecone_index_name)
        current_dimension = getattr(index_info, "dimension", None)
        if current_dimension is None and isinstance(index_info, dict):
            current_dimension = index_info.get("dimension")

        if current_dimension is not None and current_dimension != desired_dimension:
            raise RuntimeError(
                f"Pinecone index '{settings.pinecone_index_name}' has dimension "
                f"{current_dimension}, but the configured embedding model requires "
                f"{desired_dimension}. Choose a compatible model or migrate data to a new index."
            )

    if settings.pinecone_index_name not in [x["name"] for x in pc.list_indexes()]:
        pc.create_index(
            name=settings.pinecone_index_name,
            dimension=desired_dimension,
            metric="cosine",
            spec=ServerlessSpec(cloud="aws", region="us-east-1"),
        )
        while not pc.describe_index(settings.pinecone_index_name).status["ready"]:
            time.sleep(1)

    return pc.Index(settings.pinecone_index_name)





def get_vectorstore(namespace: str):
    if not namespace:
        raise ValueError("A Pinecone namespace is required")
    if namespace not in _vectorstores:
        index = ensure_index()
        _vectorstores[namespace] = PineconeVectorStore(
            index=index,
            embedding=get_embeddings(),
            namespace=namespace,
        )
    return _vectorstores[namespace]



def get_retriever(workspace_id: str, tenant_id: str):
    return get_vectorstore(workspace_id).as_retriever(
        search_kwargs={
            "k": settings.top_k,
            "filter": {
                "workspace_id": {"$eq": workspace_id},
                "tenant_id": {"$eq": tenant_id},
            },
        }
    )



def add_documents(
    chunks,
    workspace_id: str,
    tenant_id: str,
    policy_metadata: dict[str, str | None] | None = None,
):
    store = get_vectorstore(workspace_id)
    safe_policy_metadata = {
        key: value
        for key, value in (policy_metadata or {}).items()
        if value is not None
    }
    for chunk in chunks:
        chunk.metadata.update(
            {
                **safe_policy_metadata,
                "workspace_id": workspace_id,
                "tenant_id": tenant_id,
            }
        )
    return store.add_documents(chunks)