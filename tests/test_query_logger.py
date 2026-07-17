"""
tests/test_query_logger.py

Тесты для services/query_logger.py.
Проверяют логирование, коррекции, историю диалогов.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def logger(tmp_path):
    """Создаёт QueryLogger с временной БД."""
    from services.query_logger import QueryLogger
    db_path = tmp_path / "test.db"
    return QueryLogger(db_path=db_path)


# ── Логирование запросов ────────────────────────────────────────────────────

class TestLogQuery:
    def test_log_returns_id(self, logger):
        log_id = logger.log_query(
            user_id=123,
            question="сколько стоит маникюр?",
            answer="Маникюр стоит 1500₽",
        )
        assert isinstance(log_id, int)
        assert log_id > 0

    def test_log_stores_data(self, logger):
        log_id = logger.log_query(
            user_id=123,
            question="сколько стоит маникюр?",
            answer="Маникюр стоит 1500₽",
            sources=["prices.pdf"],
            top_score=0.85,
            all_scores=[0.85, 0.72, 0.61],
            has_conflict=False,
            low_relevance=False,
            latency_ms=150,
        )
        conn = logger._get_conn()
        row = conn.execute("SELECT * FROM query_log WHERE id = ?", (log_id,)).fetchone()

        assert row["user_id"] == 123
        assert row["question"] == "сколько стоит маникюр?"
        assert row["answer"] == "Маникюр стоит 1500₽"
        assert json.loads(row["sources"]) == ["prices.pdf"]
        assert row["top_score"] == pytest.approx(0.85)
        assert row["low_relevance"] == 0
        assert row["latency_ms"] == 150

    def test_log_low_relevance(self, logger):
        log_id = logger.log_query(
            user_id=456,
            question="как починить машину?",
            answer="Не нашёл информации",
            low_relevance=True,
            top_score=0.3,
        )
        conn = logger._get_conn()
        row = conn.execute("SELECT * FROM query_log WHERE id = ?", (log_id,)).fetchone()
        assert row["low_relevance"] == 1

    def test_incremental_ids(self, logger):
        id1 = logger.log_query(user_id=1, question="q1", answer="a1")
        id2 = logger.log_query(user_id=2, question="q2", answer="a2")
        assert id2 == id1 + 1


# ── Feedback ────────────────────────────────────────────────────────────────

class TestFeedback:
    def test_set_feedback(self, logger):
        log_id = logger.log_query(user_id=1, question="q", answer="a")
        logger.set_feedback(log_id, "good")

        conn = logger._get_conn()
        row = conn.execute("SELECT feedback FROM query_log WHERE id = ?", (log_id,)).fetchone()
        assert row["feedback"] == "good"

    def test_set_bad_feedback(self, logger):
        log_id = logger.log_query(user_id=1, question="q", answer="a")
        logger.set_feedback(log_id, "bad")

        conn = logger._get_conn()
        row = conn.execute("SELECT feedback FROM query_log WHERE id = ?", (log_id,)).fetchone()
        assert row["feedback"] == "bad"


# ── Коррекции ───────────────────────────────────────────────────────────────

class TestCorrections:
    def test_add_correction(self, logger):
        cid = logger.add_correction(
            question="как оформить отпуск?",
            correct_answer="Через раздел Мои документы",
        )
        assert cid > 0

    def test_find_corrections_by_keywords(self, logger):
        logger.add_correction(
            question="как оформить отпуск?",
            correct_answer="Через раздел Мои документы",
        )
        results = logger.find_corrections("как оформить отпуск")
        assert len(results) >= 1
        assert results[0]["correct_answer"] == "Через раздел Мои документы"

    def test_find_corrections_no_match(self, logger):
        logger.add_correction(
            question="как оформить отпуск?",
            correct_answer="Через раздел Мои документы",
        )
        results = logger.find_corrections("цена маникюра")
        assert len(results) == 0

    def test_list_corrections(self, logger):
        logger.add_correction(question="q1", correct_answer="a1")
        logger.add_correction(question="q2", correct_answer="a2")
        all_corrections = logger.list_corrections()
        assert len(all_corrections) == 2

    def test_delete_correction(self, logger):
        cid = logger.add_correction(question="q", correct_answer="a")
        assert logger.delete_correction(cid) is True
        assert logger.list_corrections() == []

    def test_delete_nonexistent(self, logger):
        assert logger.delete_correction(999) is False


# ── История диалогов ────────────────────────────────────────────────────────

class TestConversationHistory:
    def test_save_and_get(self, logger):
        logger.save_message(123, "human", "привет")
        logger.save_message(123, "ai", "здравствуйте!")
        logger.save_message(123, "human", "сколько маникюр?")

        history = logger.get_history(123, max_messages=10)
        assert len(history) == 3
        assert history[0]["role"] == "human"
        assert history[0]["content"] == "привет"
        assert history[1]["role"] == "ai"
        assert history[2]["role"] == "human"
        assert history[2]["content"] == "сколько маникюр?"

    def test_max_messages_limit(self, logger):
        for i in range(10):
            logger.save_message(1, "human", f"q{i}")
            logger.save_message(1, "ai", f"a{i}")

        history = logger.get_history(1, max_messages=4)
        assert len(history) == 4
        # Должны быть последние 4 сообщения
        assert history[0]["content"] == "q8"
        assert history[-1]["content"] == "a9"

    def test_separate_users(self, logger):
        logger.save_message(1, "human", "вопрос от 1")
        logger.save_message(2, "human", "вопрос от 2")

        h1 = logger.get_history(1)
        h2 = logger.get_history(2)
        assert len(h1) == 1
        assert len(h2) == 1
        assert h1[0]["content"] == "вопрос от 1"
        assert h2[0]["content"] == "вопрос от 2"

    def test_clear_history(self, logger):
        logger.save_message(1, "human", "q")
        logger.save_message(1, "ai", "a")
        logger.clear_history(1)
        assert logger.get_history(1) == []

    def test_clear_all_history(self, logger):
        logger.save_message(1, "human", "q1")
        logger.save_message(2, "human", "q2")
        logger.clear_all_history()
        assert logger.get_history(1) == []
        assert logger.get_history(2) == []

    def test_active_sessions(self, logger):
        logger.save_message(1, "human", "q1")
        logger.save_message(2, "human", "q2")
        logger.save_message(3, "human", "q3")
        assert logger.get_active_sessions() == 3


# ── Ключевые слова ──────────────────────────────────────────────────────────

class TestExtractKeywords:
    def test_basic(self):
        from services.query_logger import QueryLogger
        kw = QueryLogger._extract_keywords("как оформить отпуск?")
        assert "оформить" in kw
        assert "отпуск" in kw
        # Стоп-слова удалены
        assert "как" not in kw

    def test_stop_words_filtered(self):
        from services.query_logger import QueryLogger
        kw = QueryLogger._extract_keywords("я хочу узнать цену")
        assert "хочу" in kw or "узнать" in kw or "цену" in kw
        assert "я" not in kw

    def test_empty_input(self):
        from services.query_logger import QueryLogger
        kw = QueryLogger._extract_keywords("")
        assert kw == ""


# ── Статистика ──────────────────────────────────────────────────────────────

class TestStats:
    def test_get_stats_empty(self, logger):
        stats = logger.get_stats(hours=24)
        assert stats["total_queries"] == 0

    def test_get_stats_with_data(self, logger):
        logger.log_query(user_id=1, question="q1", answer="a1", top_score=0.8)
        logger.log_query(user_id=2, question="q2", answer="a2", top_score=0.9)
        logger.log_query(user_id=3, question="q3", answer="a3", low_relevance=True, top_score=0.3)

        stats = logger.get_stats(hours=24)
        assert stats["total_queries"] == 3
        assert stats["low_rel_count"] == 1

    def test_daily_report(self, logger):
        logger.log_query(user_id=1, question="q", answer="a", top_score=0.8)
        report = logger.build_daily_report(hours=24)
        assert "Отчёт" in report
        assert "Запросов" in report
