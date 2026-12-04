import os
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).parent
load_dotenv(BASE / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)

# ИИ-проверка описаний (необязательно). Без ключа бот работает на правилах.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "claude-opus-5-5").strip()
AI_LIMIT = int(os.getenv("AI_LIMIT", "500"))

DATA = BASE / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "carbot.db"
CATALOG_PATH = DATA / "catalog.json"

# Значения по умолчанию (меняются в боте через «⚙️ Настройки»)
DEFAULTS = {
    "interval": 30,       # минут между проверками
    "threshold": 50,      # минимальная оценка для отправки
    "disc_min": 20,       # торг: скидка от цены продавца, %
    "disc_max": 30,
    "quiet": "off",       # тихие часы, например "23-7"
    "ai_on": 1,
    "ai_used": 0,
}

OLX_PAGES = 2          # по 40 объявлений
OTOMOTO_PAGES = 2      # по 32 объявления
MAX_SEND_PER_RUN = 10  # чтобы первая проверка не завалила чат
