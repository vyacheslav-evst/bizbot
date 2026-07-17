# BizBot — Telegram RAG-ассистент для малого бизнеса

> Telegram-бот на **aiogram 3 + LangChain + FAISS + GPT-4o-mini** с защитой от галлюцинаций, системой обратной связи и коррекциями ответов.

**Автор:** [@vyacheslav-evst](https://github.com/vyacheslav-evst)  
**Стек:** Python 3.12+ · aiogram 3 · LangChain · FAISS · OpenAI API · SQLite · Docker

---

## Что делает бот

### Основной режим — RAG-ответы

Клиент задаёт вопрос текстом → бот ищет релевантные чанки в загруженных документах → генерирует ответ через LLM.

**Ключевая фича:** если релевантность низкая — бот молчит, а не галлюцинирует.

```
клиент> Сколько стоит маникюр?
бот>    Маникюр — 1500₽, педикюр — 2000₽. Источник: pricelist.pdf
        [👍] [👎]

клиент> Как починить машину?
бот>    🤔 Не нашёл релевантной информации. Свяжитесь с администратором.
        (админ получает уведомление с предложением /fix)
```

### Команды администратора

| Команда | Что делает |
|---------|-----------|
| `/upload` | Загрузить PDF/DOCX в базу знаний |
| `/stats` | Статистика: документы, чанки, запросы, feedback |
| `/reindex` | Полная переиндексация из `data/uploads/` |
| `/suspicious` | Подозрительные ответы (низкий score / 👎) |
| `/corrections` | Список всех коррекций |
| `/fix <id> ответ` | Исправить конкретный ответ |
| `/fix вопрос \| ответ` | Добавить коррекцию вручную |
| `/del_fix <id>` | Удалить коррекцию |

### Команды клиента

| Команда | Что делает |
|---------|-----------|
| `/start` | Приветствие + главное меню |
| `/help` | Справка |
| `/reset` | Сбросить историю диалога |
| `/booking` | Записаться на приём (если включено) |

---

## Как работает защита от галлюцинаций

```mermaid
flowchart TD
    Q["Клиент задаёт вопрос"] --> R["FAISS retrieval\nsimilarity_search_with_relevance_scores"]
    R --> S{"score >= 0.65?"}
    S -->|нет| N["'Не нашёл информации'\n+ уведомление админу"]
    S -->|да| C["Проверка коррекций\nв SQLite"]
    C --> L["LLM генерирует ответ\ntemperature=0.3"]
    L --> F["Кнопки 👍/👎"]
    F -->|👎| A["Админ получает уведомление\n/log_id + /fix"]
    A --> X["Коррекция → SQLite\n→ инжект в контекст\n→ следующий ответ правильный"]

    style S fill:#fe640b,color:#fff
    style N fill:#d20f39,color:#fff
    style A fill:#1e66f5,color:#fff
    style X fill:#40a02b,color:#fff
```

---

## Структура проекта

```
bizbot_project/
├── config/
│   ├── __init__.py
│   └── settings.py              # Pydantic Settings (все параметры)
├── handlers/
│   ├── __init__.py
│   ├── start_handler.py         # /start, /help, /reset + RAG-чат + feedback
│   ├── upload_handler.py        # Загрузка PDF/DOCX (admin only)
│   ├── booking_handlers.py      # FSM-запись на приём
│   ├── feedback_handler.py      # Обработка 👍/👎 кнопок
│   └── admin_handlers.py        # /stats, /suspicious, /fix, /corrections
├── services/
│   ├── __init__.py
│   ├── rag_service.py           # FAISS + score threshold + коррекции + эскалация
│   ├── query_logger.py          # SQLite: query_log, corrections, conversation_history
│   ├── document_manager.py      # Парсинг, чанкинг, индексация
│   └── booking_service.py       # Модель BookingData + уведомления
├── utils/
│   ├── __init__.py
│   ├── google_sheets.py         # gspread-интеграция
│   ├── formatters.py            # Форматирование, валидация телефона
│   └── rate_limiter.py          # Rate limiting middleware
├── tests/
│   ├── conftest.py              # Фикстуры, моки окружения
│   ├── test_query_logger.py     # 24 теста: логирование, коррекции, история
│   └── test_retriever.py        # 8 тестов: score threshold, conflict resolution
├── data/
│   ├── faiss_index/             # FAISS-индекс (создаётся автоматически)
│   ├── uploads/                 # Загруженные документы
│   └── bizbot.db                # SQLite: логи, коррекции, история
├── main.py                      # Точка входа + scheduler
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

---

## Быстрый старт

### 1. Клонировать репозиторий

```bash
git clone https://github.com/vyacheslav-evst/bizbot.git
cd bizbot
```

### 2. Создать виртуальное окружение

```bash
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Linux / macOS
```

### 3. Установить зависимости

```bash
pip install -r requirements.txt
```

### 4. Настроить `.env`

```bash
copy .env.example .env       # Windows
# cp .env.example .env       # Linux / macOS
```

Заполнить обязательные поля:

```env
BOT_TOKEN=123456:ABC-DEF...   # от @BotFather
ADMIN_CHAT_ID=123456789        # ваш Telegram ID
OPENAI_API_KEY=sk-proj-...     # от platform.openai.com
```

### 5. Запустить

```bash
python main.py
```

### Или через Docker

```bash
docker compose up -d --build
docker compose logs -f
```

---

## Конфигурация

### `.env` переменные

| Переменная | Описание | По умолчанию |
|-----------|----------|-------------|
| `BOT_TOKEN` | Токен Telegram-бота | — (обязательно) |
| `ADMIN_CHAT_ID` | Telegram ID администратора | — (обязательно) |
| `OPENAI_API_KEY` | OpenAI API ключ | — (обязательно) |
| `OPENAI_MODEL` | Модель LLM | `gpt-4o-mini` |
| `SCORE_THRESHOLD` | Минимальный cosine similarity | `0.65` |
| `CHUNK_SIZE` | Размер чанка (символы) | `1000` |
| `CHUNK_OVERLAP` | Перекрытие чанков | `200` |
| `TOP_K_RESULTS` | Чанков в контексте | `5` |
| `FEEDBACK_ENABLED` | Показывать кнопки 👍/👎 | `true` |
| `BOOKING_ENABLED` | Включить запись на приём | `true` |
| `DB_PATH` | Путь к SQLite-базе | `data/bizbot.db` |

### `business.cfg` — бизнес-настройки

```ini
BUSINESS_NAME=Салон красоты Роза
BUSINESS_TYPE=салон красоты
BOOKING_SERVICES=💅 Маникюр,💅 Педикюр,💆 Массаж
```

---

## Тесты

```bash
# Все тесты
pytest tests/ -v

# Только логирование
pytest tests/test_query_logger.py -v

# Только retriever
pytest tests/test_retriever.py -v
```

32 теста покрывают:
- `QueryLogger` — логирование, feedback, коррекции, история диалогов, статистика
- `ConflictAwareRetriever` — score threshold, conflict resolution, get_scores

---

## Зависимости

| Библиотека | Версия | Зачем |
|------------|--------|-------|
| `aiogram` | 3.7 | Telegram Bot Framework |
| `langchain` | 0.3 | RAG-пайплайн, text splitter |
| `langchain-openai` | 0.3 | ChatOpenAI, OpenAIEmbeddings |
| `langchain-community` | 0.3 | FAISS vectorstore |
| `faiss-cpu` | ≥1.12 | Векторный поиск |
| `openai` | ≥1.42 | OpenAI API |
| `pydantic-settings` | 2.4 | Конфигурация |
| `structlog` | 24.4 | Структурированное логирование |
| `apscheduler` | 3.10 | Cron-задачи (reindex, отчёты) |
| `gspread` | 6.1 | Google Sheets (booking) |

---

## Roadmap

- [x] RAG-ответы на основе PDF/DOCX
- [x] Score threshold — бот молчит при низкой релевантности
- [x] SQLite-логирование каждого запроса
- [x] Кнопки 👍/👎 на ответах
- [x] Таблица коррекций с инжектом в контекст
- [x] Эскалация на оператора при низком score
- [x] Ежедневный отчёт админу
- [x] Persistent conversation storage (SQLite)
- [x] Docker + docker-compose
- [x] 32 unit-теста
- [ ] Ежедневный автоматический отчёт админу (APScheduler)
- [ ] Миграция на RedisStorage для FSM
- [ ] Semantic search для коррекций (embedding-based вместо keyword)

---

## Что этот проект демонстрирует

Навыки:

- **RAG-пайплайн** — FAISS + LangChain + OpenAI, chunking, conflict resolution
- **Anti-hallucination** — score threshold, fallback на "не знаю", эскалация
- **Feedback loop** — 👍/👎 → SQLite → коррекции → инжект в контекст
- **Python** — async/await, Pydantic, structlog, APScheduler
- **Telegram Bots** — aiogram 3, FSM, inline keyboards, callback handlers
- **SQLite** — логирование, corrections, conversation history
- **Docker** — multi-stage build, volumes for persistence
- **Testing** — pytest, fixtures, mocks, 32 теста

---

*Pet-проект для портфолио. Telegram-бот с RAG, защитой от галлюцинаций и системой обратной связи.*
