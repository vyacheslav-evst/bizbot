"""
services/query_logger.py

Логирование каждого RAG-запроса в SQLite.
Хранит вопрос, ответ, использованные источники, score релевантности.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import structlog

from config.settings import settings

logger = structlog.get_logger(__name__)


class QueryLogger:
    """Персистентное логирование RAG-запросов в SQLite."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or settings.db_path
        self._local = threading.local()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """Thread-local connection (sqlite3 не thread-safe по умолчанию)."""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = sqlite3.connect(
                str(self._db_path),
                check_same_thread=False,
            )
            self._local.conn.row_factory = sqlite3.Row
        return self._local.conn

    def _init_db(self) -> None:
        """Создаёт таблицы, если их нет."""
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS query_log (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER NOT NULL,
                question        TEXT NOT NULL,
                answer          TEXT NOT NULL,
                sources         TEXT,
                top_score       REAL,
                all_scores      TEXT,
                has_conflict    INTEGER DEFAULT 0,
                conflict_sources TEXT,
                low_relevance   INTEGER DEFAULT 0,
                tokens_used     INTEGER,
                latency_ms      INTEGER,
                feedback        TEXT,
                created_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_query_log_user
                ON query_log(user_id);
            CREATE INDEX IF NOT EXISTS idx_query_log_created
                ON query_log(created_at);
            CREATE INDEX IF NOT EXISTS idx_query_log_low_rel
                ON query_log(low_relevance);

            CREATE TABLE IF NOT EXISTS corrections (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                query_log_id    INTEGER REFERENCES query_log(id),
                question        TEXT NOT NULL,
                wrong_answer    TEXT,
                correct_answer  TEXT NOT NULL,
                keywords        TEXT,
                fixed_by        INTEGER,
                created_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_corrections_keywords
                ON corrections(keywords);

            CREATE TABLE IF NOT EXISTS conversation_history (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                role        TEXT NOT NULL,
                content     TEXT NOT NULL,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_conv_user
                ON conversation_history(user_id);
        """)
        conn.commit()
        logger.info("query_logger_initialized", db_path=str(self._db_path))

    def log_query(
        self,
        user_id: int,
        question: str,
        answer: str,
        sources: list[str] | None = None,
        top_score: float | None = None,
        all_scores: list[float] | None = None,
        has_conflict: bool = False,
        conflict_sources: list[str] | None = None,
        low_relevance: bool = False,
        tokens_used: int | None = None,
        latency_ms: int | None = None,
    ) -> int:
        """
        Записывает один RAG-запрос в БД.

        Returns:
            ID записи (нужен для привязки feedback).
        """
        conn = self._get_conn()
        cursor = conn.execute(
            """
            INSERT INTO query_log
                (user_id, question, answer, sources, top_score, all_scores,
                 has_conflict, conflict_sources, low_relevance, tokens_used, latency_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                question,
                answer,
                json.dumps(sources or [], ensure_ascii=False),
                top_score,
                json.dumps(all_scores or [], ensure_ascii=False),
                int(has_conflict),
                json.dumps(conflict_sources or [], ensure_ascii=False),
                int(low_relevance),
                tokens_used,
                latency_ms,
            ),
        )
        conn.commit()
        row_id = cursor.lastrowid
        logger.info(
            "query_logged",
            log_id=row_id,
            user_id=user_id,
            top_score=top_score,
            low_relevance=low_relevance,
        )
        return row_id  # type: ignore[return-value]

    def set_feedback(self, log_id: int, feedback: str) -> None:
        """Проставляет feedback (good/bad) на существующую запись."""
        conn = self._get_conn()
        conn.execute(
            "UPDATE query_log SET feedback = ? WHERE id = ?",
            (feedback, log_id),
        )
        conn.commit()
        logger.info("feedback_set", log_id=log_id, feedback=feedback)

    def get_suspicious_queries(self, limit: int = 50) -> list[dict[str, Any]]:
        """
        Возвращает запросы с низким score или отрицательным feedback.
        Для ежедневного отчёта админу.
        """
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT id, user_id, question, answer, sources, top_score,
                   feedback, low_relevance, created_at
            FROM query_log
            WHERE low_relevance = 1 OR feedback = 'bad'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_stats(self, hours: int = 24) -> dict[str, Any]:
        """Статистика за последние N часов."""
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT
                COUNT(*) as total_queries,
                SUM(CASE WHEN low_relevance = 1 THEN 1 ELSE 0 END) as low_rel_count,
                SUM(CASE WHEN feedback = 'good' THEN 1 ELSE 0 END) as fb_good,
                SUM(CASE WHEN feedback = 'bad' THEN 1 ELSE 0 END) as fb_bad,
                AVG(top_score) as avg_score,
                MIN(top_score) as min_score
            FROM query_log
            WHERE created_at >= datetime('now', ? || ' hours')
            """,
            (f"-{hours}",),
        ).fetchone()
        return dict(row) if row else {}

    # ─────────────────────────────────────────────────────────────────────────
    # Коррекции
    # ─────────────────────────────────────────────────────────────────────────

    def add_correction(
        self,
        question: str,
        correct_answer: str,
        wrong_answer: str | None = None,
        query_log_id: int | None = None,
        fixed_by: int | None = None,
    ) -> int:
        """
        Сохраняет коррекцию: «на такой вопрос нужно отвечать так».
        keywords — нормализованные ключевые слова для поиска.
        """
        keywords = self._extract_keywords(question)
        conn = self._get_conn()
        cursor = conn.execute(
            """
            INSERT INTO corrections
                (query_log_id, question, wrong_answer, correct_answer, keywords, fixed_by)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (query_log_id, question, wrong_answer, correct_answer, keywords, fixed_by),
        )
        conn.commit()
        row_id = cursor.lastrowid
        logger.info("correction_added", id=row_id, question=question[:80])
        return row_id  # type: ignore[return-value]

    def find_corrections(self, question: str, limit: int = 3) -> list[dict[str, Any]]:
        """
        Ищет коррекции, релевантные вопросу.
        Использует пересечение ключевых слов (простой, но быстрый подход).
        """
        keywords = self._extract_keywords(question)
        if not keywords:
            return []

        words = keywords.split()
        conn = self._get_conn()

        # Строим WHERE: каждое ключевое слово должно быть в keywords коррекции
        conditions = " AND ".join(["keywords LIKE ?"] * len(words))
        params = [f"%{w}%" for w in words]

        rows = conn.execute(
            f"""
            SELECT id, question, correct_answer, keywords, created_at
            FROM corrections
            WHERE {conditions}
            ORDER BY created_at DESC
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()
        return [dict(row) for row in rows]

    def list_corrections(self, limit: int = 50) -> list[dict[str, Any]]:
        """Возвращает все коррекции (для админского просмотра)."""
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT id, question, correct_answer, keywords, created_at
            FROM corrections
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_correction(self, correction_id: int) -> bool:
        """Удаляет коррекцию по ID."""
        conn = self._get_conn()
        cursor = conn.execute(
            "DELETE FROM corrections WHERE id = ?", (correction_id,)
        )
        conn.commit()
        deleted = cursor.rowcount > 0
        if deleted:
            logger.info("correction_deleted", id=correction_id)
        return deleted

    @staticmethod
    def _extract_keywords(text: str) -> str:
        """
        Извлекает ключевые слова из текста.
        Убирает стоп-слова, приводит к нижнему регистру.
        """
        stop_words = {
            "и", "в", "на", "с", "по", "для", "от", "к", "о", "об",
            "не", "что", "как", "это", "мне", "все", "его", "но",
            "да", "нет", "ты", "вы", "мы", "он", "она", "они",
            "из", "за", "до", "при", "уже", "ещё", "еще", "тоже",
            "бы", "же", "ли", "быть", "мочь", "есть", "был",
            "a", "the", "is", "are", "was", "were", "be", "have",
            "has", "had", "do", "does", "did", "will", "would",
            "can", "could", "should", "may", "might", "to", "of",
            "in", "for", "on", "with", "at", "by", "from", "it",
            "this", "that", "i", "you", "he", "she", "we", "they",
        }
        words = re.findall(r"[а-яёa-z0-9]+", text.lower())
        filtered = [w for w in words if w not in stop_words and len(w) > 2]
        return " ".join(sorted(set(filtered)))

    # ─────────────────────────────────────────────────────────────────────────
    # Ежедневный отчёт
    # ─────────────────────────────────────────────────────────────────────────

    def build_daily_report(self, hours: int = 24) -> str:
        """
        Формирует текстовый отчёт для админа.
        Возвращает строку, готовую для отправки в Telegram.
        """
        stats = self.get_stats(hours=hours)
        suspicious = self.get_suspicious_queries(limit=10)
        corrections_count = self._get_corrections_count()

        total = stats.get("total_queries", 0) or 0
        low_rel = stats.get("low_rel_count", 0) or 0
        fb_good = stats.get("fb_good", 0) or 0
        fb_bad = stats.get("fb_bad", 0) or 0
        avg_score = stats.get("avg_score")

        lines = [
            f"📊 <b>Отчёт за {hours}ч</b>",
            f"{'─' * 24}",
            f"📝 Запросов: <b>{total}</b>",
            f"⚠️ Низкая релевантность: <b>{low_rel}</b>",
            f"👍 {fb_good} | 👎 {fb_bad}",
        ]

        if avg_score is not None:
            lines.append(f"📈 Ср. score: {avg_score:.3f}")

        if suspicious:
            lines.append(f"\n🔍 <b>Подозрительные ответы ({len(suspicious)}):</b>")
            for q in suspicious[:5]:
                score = f"{q['top_score']:.2f}" if q["top_score"] else "—"
                fb = q.get("feedback") or ""
                lines.append(
                    f"  • #{q['id']} score:{score} {fb}\n"
                    f"    ❓ {q['question'][:60]}"
                )

        if corrections_count > 0:
            lines.append(f"\n✅ Коррекций в базе: {corrections_count}")

        return "\n".join(lines)

    def _get_corrections_count(self) -> int:
        conn = self._get_conn()
        row = conn.execute("SELECT COUNT(*) FROM corrections").fetchone()
        return row[0] if row else 0

    # ─────────────────────────────────────────────────────────────────────────
    # История диалогов (persistent)
    # ─────────────────────────────────────────────────────────────────────────

    def save_message(self, user_id: int, role: str, content: str) -> None:
        """Сохраняет одно сообщение в историю. role: 'human' или 'ai'."""
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO conversation_history (user_id, role, content) VALUES (?, ?, ?)",
            (user_id, role, content),
        )
        conn.commit()

    def get_history(self, user_id: int, max_messages: int = 14) -> list[dict[str, str]]:
        """
        Возвращает последние max_messages сообщений пользователя.
        Возвращает список {"role": "human"/"ai", "content": "..."}.
        """
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT role, content FROM conversation_history
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, max_messages),
        ).fetchall()
        # Разворачиваем (DESC → ASC) и возвращаем
        return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]

    def clear_history(self, user_id: int) -> None:
        """Удаляет всю историю диалога пользователя."""
        conn = self._get_conn()
        conn.execute(
            "DELETE FROM conversation_history WHERE user_id = ?", (user_id,)
        )
        conn.commit()
        logger.info("history_cleared", user_id=user_id)

    def clear_all_history(self) -> None:
        """Удаляет всю историю всех пользователей (при смене индекса)."""
        conn = self._get_conn()
        conn.execute("DELETE FROM conversation_history")
        conn.commit()
        logger.info("all_history_cleared")

    def get_active_sessions(self) -> int:
        """Возвращает количество пользователей с историей за последние 24 часа."""
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT COUNT(DISTINCT user_id) FROM conversation_history
            WHERE created_at >= datetime('now', '-24 hours')
            """
        ).fetchone()
        return row[0] if row else 0


# Singleton
query_logger = QueryLogger()
