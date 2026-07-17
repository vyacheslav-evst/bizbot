"""
tests/test_retriever.py

Тесты для ConflictAwareRetriever из rag_service.py.
Мокает FAISS-индекс, проверяет фильтрацию по score и разрешение конфликтов.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from langchain_core.documents import Document

from services.rag_service import ConflictAwareRetriever


def _make_doc(content: str, source: str = "doc.pdf", **meta) -> Document:
    metadata = {"source": source, **meta}
    return Document(page_content=content, metadata=metadata)


def _mock_vectorstore(return_pairs: list[tuple[Document, float]]):
    """Создаёт мок FAISS, который возвращает заданные (doc, score) пары."""
    vs = MagicMock()
    vs.similarity_search_with_relevance_scores.return_value = return_pairs
    return vs


# ── Score threshold ─────────────────────────────────────────────────────────

class TestScoreThreshold:
    def test_below_threshold_returns_empty(self):
        doc = _make_doc("маникюр стоит 1500₽")
        vs = _mock_vectorstore([(doc, 0.4)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs, metadata_map={}, k=5, score_threshold=0.65
        )
        result = retriever.get_relevant_documents("цена маникюра")
        assert result == []

    def test_above_threshold_returns_doc(self):
        doc = _make_doc("маникюр стоит 1500₽")
        vs = _mock_vectorstore([(doc, 0.8)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs, metadata_map={}, k=5, score_threshold=0.65
        )
        result = retriever.get_relevant_documents("цена маникюра")
        assert len(result) == 1
        assert result[0].page_content == "маникюр стоит 1500₽"

    def test_mixed_scores_filters_correctly(self):
        high = _make_doc("релевантный чанк")
        low = _make_doc("нерелевантный чанк")
        vs = _mock_vectorstore([(high, 0.9), (low, 0.3)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs, metadata_map={}, k=5, score_threshold=0.65
        )
        result = retriever.get_relevant_documents("вопрос")
        assert len(result) == 1
        assert result[0].page_content == "релевантный чанк"

    def test_custom_threshold(self):
        doc = _make_doc("текст")
        vs = _mock_vectorstore([(doc, 0.5)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs, metadata_map={}, k=5, score_threshold=0.3
        )
        result = retriever.get_relevant_documents("вопрос")
        assert len(result) == 1


# ── Conflict resolution ─────────────────────────────────────────────────────

class TestConflictResolution:
    def test_single_source_no_conflict(self):
        d1 = _make_doc("чанк 1", "old.pdf")
        d2 = _make_doc("чанк 2", "old.pdf")
        vs = _mock_vectorstore([(d1, 0.9), (d2, 0.8)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs,
            metadata_map={
                "old.pdf": {"upload_date": "2024-01-01T00:00:00"},
            },
            k=5,
        )
        result = retriever.get_relevant_documents("вопрос")
        assert len(result) == 2
        assert all(d.metadata.get("source") == "old.pdf" for d in result)

    def test_newer_source_wins(self):
        old = _make_doc("старая цена", "old.pdf")
        new = _make_doc("новая цена", "new.pdf")
        vs = _mock_vectorstore([(old, 0.9), (new, 0.85)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs,
            metadata_map={
                "old.pdf": {"upload_date": "2024-01-01T00:00:00"},
                "new.pdf": {"upload_date": "2024-06-01T00:00:00"},
            },
            k=5,
        )
        result = retriever.get_relevant_documents("цена")
        assert len(result) == 1
        assert result[0].metadata["source"] == "new.pdf"

    def test_equal_dates_mark_conflict(self):
        d1 = _make_doc("цена из файла A", "a.pdf")
        d2 = _make_doc("цена из файла B", "b.pdf")
        vs = _mock_vectorstore([(d1, 0.9), (d2, 0.85)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs,
            metadata_map={
                "a.pdf": {"upload_date": "2024-06-01T00:00:00"},
                "b.pdf": {"upload_date": "2024-06-01T00:00:00"},
            },
            k=5,
        )
        result = retriever.get_relevant_documents("цена")
        assert len(result) == 2
        assert any(d.metadata.get("conflict") is True for d in result)


# ── get_scores ──────────────────────────────────────────────────────────────

class TestGetScores:
    def test_returns_all_scores(self):
        d1 = _make_doc("чанк 1")
        d2 = _make_doc("чанк 2")
        vs = _mock_vectorstore([(d1, 0.9), (d2, 0.6)])
        retriever = ConflictAwareRetriever(
            vectorstore=vs, metadata_map={}, k=5, score_threshold=0.65
        )
        scores = retriever.get_scores("вопрос")
        assert scores == [0.9, 0.6]
