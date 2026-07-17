# BizBot — Telegram-ассистент для малого бизнеса

RAG-бот на `aiogram 3` + `LangChain` + `FAISS` + `gpt-4o-mini` с системой обратной связи, скорингом релевантности и коррекциями ответов.

---

## Что умеет

- **RAG-ответы** на основе загруженных PDF/DOCX документов
- **Score threshold** — если релевантность низкая, бот молчит, а не галлюцинирует
- **Кнопки 👍/👎** на ответах — пользователь может оценить
- **SQLite-логирование** — каждый вопрос, ответ, score, latency
- **Коррекции** — админ может исправить конкретный ответ, и бот запомнит
- **Эскалация** — при низком score мгновенное уведомление админу
- **Ежедневный отчёт** — статистика + подозрительные ответы
- **Booking** — запись на приём через FSM (Google Sheets)

---

## Структура проекта

```
bizbot_project/
├── config/
│   ├── settings.py              # Pydantic Settings (все параметры)
│   └── google_credentials.json  # (опционально, для Google Sheets)
├── handlers/
│   ├── start_handler.py         # /start, /help, /reset + RAG-чат + feedback
│   ├── upload_handler.py        # Загрузка PDF/DOCX (admin only)
│   ├── booking_handlers.py      # FSM-запись на приём
│   ├── feedback_handler.py      # Обработка 👍/👎 кнопок
│   └── admin_handlers.py        # /stats, /suspicious, /fix, /corrections
├── services/
│   ├── rag_service.py           # FAISS + score threshold + коррекции + эскалация
│   ├── query_logger.py          # SQLite: query_log, corrections, conversation_history
│   ├── document_manager.py      # Парсинг, чанкинг, индексация
│   └── booking_service.py       # Модель BookingData + уведомления
├── utils/
│   ├── google_sheets.py         # gspread-интеграция
│   ├── formatters.py            # Форматирование, валидация телефона
│   └── rate_limiter.py          # Rate limiting middleware
├── data/
│   ├── faiss_index/             # FAISS-индекс (создаётся автоматически)
│   ├── uploads/                 # Загруженные документы
│   └── bizbot.db                # SQLite: логи, коррекции, история
├── logs/
│   └── bot.log                  # Operational logs (rotating, 5 MB)
├── main.py                      # Точка входа + scheduler
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

---

## Быстрый старт

### Вариант 1: Локально

```bash
cd C:\bizbot_project
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
copy .env.example .env       # Заполнить токены
python main.py
```

### Вариант 2: Docker

```bash
copy .env.example .env       # Заполнить токены
docker compose up -d --build
docker compose logs -f       # Логи
```

Data (`data/`) и logs (`logs/`) монтируются как volumes — переживают пересборку.

---

## Настройка .env

| Переменная | Обязательно | Описание |
|---|---|---|
| `BOT_TOKEN` | Да | Токен от @BotFather |
| `ADMIN_CHAT_ID` | Да | Telegram ID администратора |
| `OPENAI_API_KEY` | Да | API-ключ OpenAI |
| `SCORE_THRESHOLD` | Нет | Порог релевантности (по умолчанию 0.65) |
| `CHUNK_SIZE` | Нет | Размер чанка в символах (по умолчанию 1000) |
| `TOP_K_RESULTS` | Нет | Количество чанков в контексте (по умолчанию 5) |
| `FEEDBACK_ENABLED` | Нет | Показывать кнопки оценки (по умолчанию true) |
| `GOOGLE_SHEET_ID` | Нет | ID таблицы для booking |

---

## Команды

### Клиент

| Действие | Как |
|---|---|
| Задать вопрос | Просто написать текст |
| Записаться | `/booking` или кнопка «📅 Записаться» |
| Сбросить историю | `/reset` |

### Администратор

| Команда | Описание |
|---|---|
| `/upload` | Загрузить PDF/DOCX в базу знаний |
| `/stats` | Статистика: документы, чанки, запросы, feedback |
| `/reindex` | Полная переиндексация из `data/uploads/` |
| `/suspicious` | Подозрительные ответы (низкий score / 👎) |
| `/corrections` | Список всех коррекций |
| `/fix <id> ответ` | Добавить коррекцию к записи из query_log |
| `/fix вопрос \| ответ` | Добавить коррекцию вручную |
| `/del_fix <id>` | Удалить коррекцию |

---

## Как работает обратная связь

```
Пользователь задаёт вопрос
        │
        ▼
  FAISS retrieval с score
        │
   score >= 0.65?
      /        \
    нет         да
     │           │
  "Не знаю"    LLM генерирует ответ
  + notify       │
  admin       Кнопки 👍/👎 (на открытых вопросах)
                 │
            пользователь нажимает 👎
                 │
            admin получает уведомление
                 │
            admin делает /fix
                 │
            коррекция → SQLite → инжект в контекст
                 │
            следующий похожий вопрос → правильный ответ
```

---

## Архитектурные заметки

- **Score threshold** (`rag_service.py:69-83`): `similarity_search_with_relevance_scores` фильтрует чанки. Если ни один не прошёл порог — LLM не вызывается.
- **Коррекции** (`rag_service.py:435-444`): перед вызовом LLM проверяем SQLite на совпадение ключевых слов. Если нашли — инжектим в контекст.
- **Эскалация** (`rag_service.py:520-542`): при `low_relevance` мгновенное уведомление админу с кнопкой `/fix`.
- **История диалогов** хранится в SQLite (`conversation_history`), переживает рестарты.
- **FAISS-индекс** сохраняется на диск — переживает рестарты бота.
- **Ежедневный отчёт** в 09:00 UTC через APScheduler.

---

## Стек

| Компонент | Технология |
|---|---|
| Bot framework | aiogram 3.7 |
| LLM | OpenAI gpt-4o-mini |
| Embeddings | OpenAI text-embedding-3-small |
| Vector store | FAISS (CPU) |
| RAG pipeline | LangChain 0.3 |
| Database | SQLite |
| Scheduler | APScheduler |
| Logging | structlog + rotating file |
| Config | Pydantic Settings |
