"""Общие кнопки и мелкие помощники интерфейса."""
import re
from datetime import datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

# «32 000» склеиваем только по тройкам цифр, чтобы «2017 31,5k» не стало одним числом
NUM = r"(\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?"

BTN_SEARCHES, BTN_NEW, BTN_RUN, BTN_STATS, BTN_SETTINGS = "🔎 Мои поиски", "➕ Новый поиск", "⚡ Проверить сейчас", "📊 Статистика", "⚙️ Настройки"
BTN_GARAGE, BTN_MARKET = "🚗 Гараж", "📈 Рынок"
MENU_BUTTONS = {BTN_SEARCHES, BTN_NEW, BTN_RUN, BTN_STATS, BTN_SETTINGS, BTN_GARAGE, BTN_MARKET}
MAIN_KB = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
    [KeyboardButton(text=BTN_NEW), KeyboardButton(text=BTN_SEARCHES)],
    [KeyboardButton(text=BTN_GARAGE), KeyboardButton(text=BTN_MARKET)],
    [KeyboardButton(text=BTN_RUN), KeyboardButton(text=BTN_STATS), KeyboardButton(text=BTN_SETTINGS)],
], input_field_placeholder="🎙 Скажи или напиши: «гольф дизель 2015-2018 до 40 тысяч»")


def btn(text, cb=None, url=None):
    return InlineKeyboardButton(text=text, url=url) if url else InlineKeyboardButton(text=text, callback_data=cb)


def markup(rows):
    rows = [[b for b in r if b] for r in rows if r]
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


PRICE_END_RE = re.compile(rf"(?<![\d.,])({NUM})\s*(k|к|тыс\w*)?\s*(zł|zl|зл|злот\w*)?\s*$", re.I)


def split_price(text):
    """«Golf VII 2016 1.6 TDI 32000» → ("Golf VII 2016 1.6 TDI", 32000). Год в конце ценой не считается."""
    m = PRICE_END_RE.search(text.strip())
    if not m:
        return text.strip(), None
    num = float(m.group(1).replace(" ", "").replace(",", "."))
    if m.group(3):
        num *= 1000
    if num < 1000 or (not m.group(3) and 1980 <= num <= 2035):
        return text.strip(), None
    return text[:m.start()].strip(" ,-—") or text.strip(), int(num)


MONEY_RE = re.compile(rf"({NUM})\s*(k|к|тыс\w*)?", re.I)


def parse_money(text):
    """«32000», «32 000», «32k», «32,5 тыс» → 32000 / 32500. Возвращает (сумма, остаток текста)."""
    m = MONEY_RE.search(text or "")
    if not m:
        return None, text
    num = float(m.group(1).replace(" ", "").replace(",", "."))
    if m.group(3):
        num *= 1000
    rest = (text[:m.start()] + text[m.end():]).strip(" ,.-—")
    return int(num), rest


def ddmm(ts):
    return datetime.fromtimestamp(ts).strftime("%d.%m") if ts else "—"


def in_quiet(quiet, hour=None):
    """quiet = "23-7" → True с 23:00 до 06:59."""
    if not quiet or quiet == "off":
        return False
    a, b = (int(x) for x in quiet.split("-"))
    h = datetime.now().hour if hour is None else hour
    return a <= h < b if a < b else h >= a or h < b
