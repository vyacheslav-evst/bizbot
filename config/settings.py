"""
config/settings.py
Централизованная конфигурация через Pydantic Settings.
Технические параметры (токены, ключи) — из .env
Бизнес-настройки — из business.cfg (или тоже из .env, если нужно переопределить)
"""
from pathlib import Path
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Порядок важен: business.cfg читается первым, .env может переопределить
        env_file=("business.cfg", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Telegram ──────────────────────────────────────────────────────────────
    bot_token: str = Field(..., description="Токен Telegram-бота от @BotFather")
    admin_chat_id: int = Field(..., description="Telegram ID администратора")

    # ── OpenAI ────────────────────────────────────────────────────────────────
    openai_api_key: str = Field(..., description="API-ключ OpenAI")
    openai_model: str = Field(default="gpt-4o-mini")
    openai_embedding_model: str = Field(default="text-embedding-3-small")

    # ── Пути ──────────────────────────────────────────────────────────────────
    faiss_index_path: Path = Field(default=Path("data/faiss_index"))
    uploads_path: Path = Field(default=Path("data/uploads"))

    # ── Google Sheets ─────────────────────────────────────────────────────────
    google_credentials_path: Path = Field(default=Path("config/google_credentials.json"))
    google_sheet_id: str = Field(default="", description="ID Google таблицы")
    bookings_worksheet: str = Field(default="Bookings")

    # ── RAG параметры ─────────────────────────────────────────────────────────
    chunk_size: int = Field(default=1000, ge=200, le=4000)
    chunk_overlap: int = Field(default=200, ge=0)
    top_k_results: int = Field(default=5, ge=1, le=20)
    memory_max_messages: int = Field(default=14, ge=2, le=50)
    score_threshold: float = Field(
        default=0.65, ge=0.0, le=1.0,
        description="Минимальный cosine similarity для релевантного чанка. Ниже — считаем что ответа нет.",
    )

    # ── Query log (SQLite) ───────────────────────────────────────────────────
    db_path: Path = Field(default=Path("data/bizbot.db"), description="Путь к SQLite-базе логов")
    feedback_enabled: bool = Field(default=True, description="Показывать кнопки оценки ответов")

    # ── Бизнес-настройки ─────────────────────────────────────────────────────
    business_name: str = Field(default="наш салон", description="Название бизнеса")
    business_type: str = Field(default="салон красоты", description="Тип бизнеса (салон, клиника, кафе...)")
    business_welcome: str = Field(
        default="Добро пожаловать! Я — виртуальный ассистент. Помогу ответить на вопросы и оформить заявку.",
        description="Приветственное сообщение боту"
    )
    business_prompt_extra: str = Field(
        default="",
        description="Дополнительные инструкции для бота (тон, специфика бизнеса)"
    )
    booking_enabled: bool = Field(default=True, description="Включить функцию записи")
    booking_button_text: str = Field(default="📅 Записаться", description="Текст кнопки записи")
    booking_services: str = Field(
        default="",
        description="Список услуг через запятую для кнопок записи. Если пусто — показывается поле ввода"
    )

    # ── Rate limiting ─────────────────────────────────────────────────────────
    rate_limit_messages: int = Field(default=20, description="Макс. сообщений в час от одного пользователя")

    # ── Отладка ───────────────────────────────────────────────────────────────
    debug: bool = Field(default=False)
    log_level: str = Field(default="INFO")

    @field_validator("faiss_index_path", "uploads_path", mode="after")
    @classmethod
    def ensure_dirs_exist(cls, v: Path) -> Path:
        """Автоматически создаёт директории при старте."""
        v.mkdir(parents=True, exist_ok=True)
        return v

    @property
    def faiss_index_file(self) -> Path:
        """Полный путь к файлу индекса FAISS."""
        return self.faiss_index_path / "index.faiss"

    @property
    def faiss_metadata_file(self) -> Path:
        """Путь к файлу метаданных (маппинг chunk_id → источник/дата)."""
        return self.faiss_index_path / "metadata.json"

    @field_validator("db_path", mode="after")
    @classmethod
    def ensure_db_dir(cls, v: Path) -> Path:
        v.parent.mkdir(parents=True, exist_ok=True)
        return v


# Singleton — импортируется по всему проекту
settings = Settings()
