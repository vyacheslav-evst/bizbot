"""
new_client.py

Automates creating a new client deployment by:
  1. Copying the template folder to a new directory
  2. Filling in .env (BOT_TOKEN, ADMIN_CHAT_ID)
  3. Filling in business.cfg (name, type, welcome, services)
  4. Clearing data/faiss_index/ and data/uploads/

Usage:
    python new_client.py
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
# Config
# ─────────────────────────────────────────────────────────────────────────────

# Root folder that holds all client deployments.
# The script itself lives inside the template; we derive the root from CWD.
TEMPLATE_DIR = Path(__file__).parent.resolve()
CLIENTS_ROOT = TEMPLATE_DIR.parent  # one level up from template


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def ask(prompt: str, default: str = "") -> str:
    """Prompt user for input; return default if user presses Enter."""
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value if value else default


def ask_required(prompt: str) -> str:
    """Prompt until a non-empty value is provided."""
    while True:
        value = input(f"{prompt}: ").strip()
        if value:
            return value
        print("  ⚠  Это поле обязательно. Введи значение.")


def clear_dir_contents(path: Path) -> None:
    """Remove all files inside a directory but keep the directory itself."""
    if path.exists():
        for item in path.iterdir():
            if item.is_file():
                item.unlink()
            elif item.is_dir():
                shutil.rmtree(item)


def copy_template(dest: Path) -> None:
    """Copy template folder to dest, skipping venv/ and data/ contents."""
    skip_dirs = {"venv", "__pycache__"}
    skip_files = {".env"}  # will be written fresh

    def ignore_fn(src: str, names: list[str]) -> set[str]:
        result = set()
        for name in names:
            if name in skip_dirs:
                result.add(name)
            # skip .pyc files
            if name.endswith(".pyc"):
                result.add(name)
        return result

    shutil.copytree(str(TEMPLATE_DIR), str(dest), ignore=ignore_fn)

    # Clear data dirs in the copy (they were copied with content)
    clear_dir_contents(dest / "data" / "faiss_index")
    clear_dir_contents(dest / "data" / "uploads")


def write_env(dest: Path, bot_token: str, admin_chat_id: str, openai_key: str) -> None:
    """Write a fresh .env file for the new client."""
    env_example = TEMPLATE_DIR / ".env.example"
    if env_example.exists():
        template_text = env_example.read_text(encoding="utf-8")
    else:
        template_text = (
            "BOT_TOKEN=\nADMIN_CHAT_ID=\nOPENAI_API_KEY=\n"
            "OPENAI_MODEL=gpt-4o-mini\nOPENAI_EMBEDDING_MODEL=text-embedding-3-small\n"
            "DEBUG=false\nLOG_LEVEL=INFO\n"
        )

    def replace_line(text: str, key: str, value: str) -> str:
        lines = text.splitlines()
        result = []
        for line in lines:
            if line.startswith(f"{key}="):
                result.append(f"{key}={value}")
            else:
                result.append(line)
        return "\n".join(result) + "\n"

    text = replace_line(template_text, "BOT_TOKEN", bot_token)
    text = replace_line(text, "ADMIN_CHAT_ID", admin_chat_id)
    text = replace_line(text, "OPENAI_API_KEY", openai_key)

    (dest / ".env").write_text(text, encoding="utf-8")


def write_business_cfg(
    dest: Path,
    name: str,
    btype: str,
    welcome: str,
    services: str,
    booking_button: str,
    prompt_extra: str,
) -> None:
    """Write business.cfg for the new client."""
    cfg_content = f"""# ── Бизнес-настройки ─────────────────────────────────────────────────────────
BUSINESS_NAME={name}
BUSINESS_TYPE={btype}
BUSINESS_WELCOME={welcome}
BUSINESS_PROMPT_EXTRA={prompt_extra}

# ── Запись (booking) ──────────────────────────────────────────────────────────
BOOKING_ENABLED=true
BOOKING_BUTTON_TEXT={booking_button}
# Список услуг через запятую — появятся как кнопки. Если пусто — ввод вручную.
BOOKING_SERVICES={services}

# ── Защита от спама ───────────────────────────────────────────────────────────
RATE_LIMIT_MESSAGES=20
"""
    (dest / "business.cfg").write_text(cfg_content, encoding="utf-8")


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    print("=" * 60)
    print("  BizBot — Мастер подключения нового клиента")
    print("=" * 60)
    print()

    # ── Step 1: folder name ───────────────────────────────────────────────────
    print("ШАГ 1: Имя папки клиента")
    print("  Используй латиницу без пробелов. Пример: salon_rosa, stomatology_ulybka")
    folder_name = ask_required("  Имя папки")
    dest = CLIENTS_ROOT / folder_name

    if dest.exists():
        print(f"\n  ❌ Папка '{dest}' уже существует.")
        overwrite = ask("  Перезаписать? (yes/no)", default="no")
        if overwrite.lower() not in ("yes", "y", "да"):
            print("  Отмена.")
            sys.exit(0)
        shutil.rmtree(dest)

    # ── Step 2: Telegram credentials ─────────────────────────────────────────
    print("\nШАГ 2: Telegram-данные клиента")
    bot_token = ask_required("  BOT_TOKEN (от @BotFather)")
    admin_chat_id = ask_required("  ADMIN_CHAT_ID (числовой Telegram ID клиента)")

    # ── Step 3: OpenAI key ────────────────────────────────────────────────────
    print("\nШАГ 3: OpenAI API Key")
    default_key = _read_current_openai_key()
    if default_key:
        print(f"  Твой текущий ключ: {default_key[:12]}... (нажми Enter чтобы использовать его)")
    openai_key = ask("  OPENAI_API_KEY", default=default_key)
    if not openai_key:
        openai_key = ask_required("  OPENAI_API_KEY (обязательно)")

    # ── Step 4: Business settings ─────────────────────────────────────────────
    print("\nШАГ 4: Настройки бизнеса")
    business_name = ask_required("  Название бизнеса (например: Салон Роза)")
    business_type = ask("  Тип бизнеса", default="салон красоты")
    welcome = ask(
        "  Приветственное сообщение",
        default=f"Добро пожаловать в {business_name}! Чем могу помочь?",
    )
    services = ask(
        "  Список услуг через запятую (или Enter чтобы пропустить)",
        default="",
    )
    booking_button = ask("  Текст кнопки записи", default="📅 Записаться")
    prompt_extra = ask(
        "  Доп. инструкции для бота (тон, специфика — или Enter чтобы пропустить)",
        default="",
    )

    # ── Step 5: Copy & configure ──────────────────────────────────────────────
    print(f"\nСоздаю папку клиента: {dest}")
    copy_template(dest)
    print("  ✅ Папка скопирована")

    write_env(dest, bot_token, admin_chat_id, openai_key)
    print("  ✅ .env записан")

    write_business_cfg(dest, business_name, business_type, welcome, services, booking_button, prompt_extra)
    print("  ✅ business.cfg записан")

    # Ensure venv symlink or note
    print("\n" + "=" * 60)
    print("  ✅ Готово!")
    print("=" * 60)
    print(f"""
Следующие шаги:
  1. Перейди в папку клиента:
       cd "{dest}"

  2. Создай и активируй виртуальное окружение:
       python -m venv venv
       venv\\Scripts\\activate

  3. Установи зависимости:
       pip install -r requirements.txt --prefer-binary
       pip install "langchain-core==0.3.65" "langsmith==0.2.11" --no-deps

  4. Запусти бота:
       python main.py

  5. Загрузи документ клиента:
       Открой Telegram → найди бота → отправь PDF/DOCX с прайсом/FAQ
""")


def _read_current_openai_key() -> str:
    """Try to read OPENAI_API_KEY from the template .env."""
    env_path = TEMPLATE_DIR / ".env"
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("OPENAI_API_KEY="):
            return line.split("=", 1)[1].strip()
    return ""


if __name__ == "__main__":
    main()
