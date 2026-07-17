"""
tests/conftest.py

Фикстуры и настройка окружения для тестов.
Устанавливает переменные окружения ДО импорта модулей проекта.
"""
import os
import tempfile

# Устанавливаем обязательные переменные окружения до импорта Settings
os.environ.setdefault("BOT_TOKEN", "test:fake_token")
os.environ.setdefault("ADMIN_CHAT_ID", "12345")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-fake")

# Временная БД для тестов (не затрагиваем рабочую)
_tmp_dir = tempfile.mkdtemp()
os.environ.setdefault("DB_PATH", os.path.join(_tmp_dir, "test.db"))
