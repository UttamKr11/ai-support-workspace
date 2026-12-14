import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from langchain_core.documents import Document

from app.rag import vectorstore
from app.rag.workflow import after_kb, direct_answer, out_of_scope, route_after_router


class WorkspaceRetrievalTests(unittest.TestCase):
    def test_retriever_always_filters_by_workspace_and_tenant(self):
        vector_store = Mock()
        vector_store.as_retriever.return_value = "retriever"
        with patch.object(vectorstore, "get_vectorstore", return_value=vector_store) as get_store:
            result = vectorstore.get_retriever("hr", "tenant-a")

        self.assertEqual(result, "retriever")
        get_store.assert_called_once_with("hr")
        vector_store.as_retriever.assert_called_once_with(
            search_kwargs={
                "k": vectorstore.settings.top_k,
                "filter": {
                    "workspace_id": {"$eq": "hr"},
                    "tenant_id": {"$eq": "tenant-a"},
                },
            }
        )

    def test_add_documents_applies_scope_metadata(self):
        vector_store = Mock()
        vector_store.add_documents.return_value = ["vector-id"]
        document = Document(page_content="policy", metadata={"source": "policy.md"})
        with patch.object(vectorstore, "get_vectorstore", return_value=vector_store) as get_store:
            result = vectorstore.add_documents(
                [document],
                "hr",
                "tenant-a",
                policy_metadata={
                    "policy_version": "v2",
                    "effective_from": None,
                    "tenant_id": "untrusted",
                },
            )

        self.assertEqual(result, ["vector-id"])
        get_store.assert_called_once_with("hr")
        self.assertEqual(document.metadata["workspace_id"], "hr")
        self.assertEqual(document.metadata["tenant_id"], "tenant-a")
        self.assertEqual(document.metadata["policy_version"], "v2")
        self.assertNotIn("effective_from", document.metadata)

    def test_vectorstores_are_cached_per_workspace_namespace(self):
        with (
            patch.object(vectorstore, "_vectorstores", {}),
            patch.object(vectorstore, "ensure_index", return_value="index"),
            patch.object(vectorstore, "get_embeddings", return_value="embedding"),
            patch.object(
                vectorstore,
                "PineconeVectorStore",
                side_effect=[Mock(), Mock()],
            ) as store_factory,
        ):
            hr_store = vectorstore.get_vectorstore("hr")
            self.assertIs(vectorstore.get_vectorstore("hr"), hr_store)
            it_store = vectorstore.get_vectorstore("it")

        self.assertIsNot(hr_store, it_store)
        self.assertEqual(
            [call.kwargs["namespace"] for call in store_factory.call_args_list],
            ["hr", "it"],
        )

    def test_dimension_mismatch_does_not_delete_existing_index(self):
        pinecone = Mock()
        pinecone.list_indexes.return_value = [{"name": "shared-index"}]
        pinecone.describe_index.return_value = SimpleNamespace(dimension=3072)
        with (
            patch.object(vectorstore.settings, "pinecone_api_key", "test-key"),
            patch.object(vectorstore.settings, "pinecone_index_name", "shared-index"),
            patch.object(vectorstore.settings, "embedding_model", "text-embedding-3-small"),
            patch.object(vectorstore, "Pinecone", return_value=pinecone),
        ):
            with self.assertRaisesRegex(RuntimeError, "migrate data to a new index"):
                vectorstore.ensure_index()

        pinecone.delete_index.assert_not_called()

    def test_weak_evidence_escalates_to_workspace_guidance(self):
        self.assertEqual(after_kb({"kb_grade": "weak"}), "insufficient")

    def test_out_of_scope_evidence_is_refused(self):
        self.assertEqual(after_kb({"kb_grade": "out_of_scope"}), "out_of_scope")

    def test_weak_evidence_never_falls_back_to_external_answers(self):
        state = {"kb_grade": "weak"}
        self.assertEqual(after_kb(state), "insufficient")

    def test_router_distinguishes_casual_and_out_of_scope_messages(self):
        self.assertEqual(route_after_router({"source_used": "kb"}), "retrieve_kb")
        self.assertEqual(route_after_router({"source_used": "casual"}), "direct_answer")
        self.assertEqual(route_after_router({"source_used": "out_of_scope"}), "out_of_scope")

    def test_casual_response_is_a_workspace_redirect_not_free_form_answer(self):
        state = {
            "workspace_profile": {"display_name": "IT Support"},
            "question": "Hi",
            "trace": [],
        }
        with patch("app.rag.workflow.llm") as language_model:
            result = direct_answer(state)

        language_model.assert_not_called()
        self.assertIn("IT Support", result["answer"])
        self.assertEqual(result["source_used"], "direct")

    def test_out_of_scope_response_refuses_unrelated_questions(self):
        state = {
            "workspace_profile": {"display_name": "IT Support"},
            "trace": [],
        }
        with patch("app.rag.workflow.llm") as language_model:
            result = out_of_scope(state)

        language_model.assert_not_called()
        self.assertIn("IT Support", result["answer"])
        self.assertEqual(result["source_used"], "out_of_scope")


if __name__ == "__main__":
    unittest.main()
