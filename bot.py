import asyncio
import html
import io
import logging
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, ErrorEvent, Message

import ai
import analytics
import catalog
import db
import defects
import details
import garage
import monitor
import query_parser
import voice
import learner as learners
from config import AI_LIMIT, BOT_TOKEN
from learner import MIN_LABELS
from ui import (BTN_NEW, BTN_RUN, BTN_SEARCHES, BTN_SETTINGS, BTN_STATS, MAIN_KB, MENU_BUTTONS, btn, in_quiet,
                markup)
from version import CHANGES, VERSION

log = logging.getLogger("bot")
router = Router()

PER_PAGE = 24

# порядок шагов мастера и какие параметры каждый шаг заполняет
STEPS = ["make", "model", "gen", "engine", "years", "budget", "mileage", "gearbox", "seller", "summary"]
STEP_KEYS = {
    "make": ["make", "make_name"], "model": ["model", "model_name"], "gen": ["generation", "gen_name"],
    "engine": ["fuel", "power", "engine_label", "cap_from", "cap_to"], "years": ["year_from", "year_to"],
    "budget": ["price_from", "price_to"], "mileage": ["mileage_to"], "gearbox": ["gearbox"], "seller": ["seller"],
}


class NS(StatesGroup):
    make_text = State()
    years = State()
    budget = State()


owner_id = db.owner_id  # владелец видит список людей (/users) и управляет ИИ


def back_row(step):
    return [btn("⬅️ Назад", f"bk:{step}"), btn("❌ Отмена", "ns:cancel")]


async def show(msg: Message, text, kb, edit):
    if edit:
        try:
            await msg.edit_text(text, reply_markup=kb, disable_web_page_preview=True)
            return
        except TelegramBadRequest:
            pass
    await msg.answer(text, reply_markup=kb, disable_web_page_preview=True)


def reset_after(p, step):
    """Выбрал заново на шаге step — всё, что было выбрано после него, сбрасываем."""
    for s in STEPS[STEPS.index(step) + 1:]:
        for k in STEP_KEYS.get(s, []):
            p.pop(k, None)
    return p


async def get_p(state):
    return (await state.get_data()).get("p", {})


# ---------- старт ----------
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    u = m.from_user
    if not await owner_id():
        await db.set_setting("owner_id", u.id)
    if await db.add_user(u.id, u.full_name, u.username) and u.id != await owner_id():
        try:
            await m.bot.send_message(await owner_id(), f"👤 Новый пользователь: <b>{html.escape(u.full_name)}</b>"
                                     + (f" @{u.username}" if u.username else "") + f" (id {u.id})")
        except Exception:
            log.warning("owner notify failed")
    await m.answer(f"👋 Бот-перекуп <b>v{VERSION}</b>: ищу машины на <b>OLX</b> и <b>Otomoto</b>, оцениваю цену, ликвидность и качество "
                   "(1–100) и присылаю тебе то, что стоит взять. Поиски и подборка у каждого свои.\n\n"
                   "🎙 <b>Можно голосом или текстом:</b> «шкода октавия дизель 2015–2018 до 40 тысяч автомат» — "
                   "я подберу варианты, а ты выберешь. Уточнение вроде «а теперь до 50 тысяч» дополнит прошлый запрос.\n\n"
                   "Всегда отсеиваю: англики, после ДТП, не на ходу, без польской регистрации.\n"
                   "Жми 👍/👎 под предложениями — я учусь твоему вкусу.\n"
                   "⭐ «В гараж» — избранное и учёт сделок: статусы, покупка, расходы, продажа, прибыль, напоминания.\n"
                   "📈 «Рынок» — горячие модели, цены по неделям и годам, рейтинг перекупов.\n\n"
                   "Что нового — /version", reply_markup=MAIN_KB)


@router.message(Command("version"))
async def version_cmd(m: Message):
    lines = [f"🏷 <b>Версия {VERSION}</b>\n"]
    for v, text in CHANGES[:5]:
        lines.append(f"<b>{v}</b> — {html.escape(text)}")
    await m.answer("\n".join(lines))


# ---------- экраны мастера ----------
def list_kb(items, prefix, page, extra_rows=(), cols=3):
    chunk = items[page * PER_PAGE:(page + 1) * PER_PAGE]
    btns = [btn(f"{x['name']} ({x['count']})" if x.get("count") else x["name"], f"{prefix}:{x['id']}") for x in chunk]
    rows = [btns[i:i + cols] for i in range(0, len(btns), cols)]
    nav = []
    if page > 0:
        nav.append(btn("◀️", f"pg:{prefix}:{page - 1}"))
    if (page + 1) * PER_PAGE < len(items):
        nav.append(btn("▶️", f"pg:{prefix}:{page + 1}"))
    if nav:
        rows.append(nav)
    return markup(rows + list(extra_rows))


def title_of(p):
    return " ".join(x for x in (p.get("make_name"), p.get("model_name"), p.get("gen_name")) if x)


async def scr_make(msg, state, edit=True, page=0, items=None):
    await state.set_state(None)
    makes = items or await catalog.makes()
    await show(msg, "🚗 <b>Шаг 1. Марка</b> (в скобках — машин на Otomoto):",
               list_kb(makes, "mk", page, [[btn("🔤 Найти марку по названию", "mktext")], [btn("❌ Отмена", "ns:cancel")]]),
               edit)


async def scr_model(msg, state, edit=True, page=0):
    await state.set_state(None)
    p = await get_p(state)
    await show(msg, f"🚗 {html.escape(p['make_name'])}\n<b>Шаг 2. Модель:</b>",
               list_kb(await catalog.models(p["make"]), "md", page, [[btn("🔀 Любая модель", "md:*")], back_row("model")]),
               edit)


async def scr_gen(msg, state, edit=True):
    await state.set_state(None)
    p = await get_p(state)
    gens = await catalog.gens(p["make"], p["model"])
    await show(msg, f"🚗 {html.escape(title_of(p))}\n<b>Шаг 3. Поколение:</b>",
               list_kb(gens, "gn", 0, [[btn("🔀 Любое поколение", "gn:*")], back_row("gen")], cols=2), edit)


async def scr_engine(msg, state, edit=True):
    """Мотор: для конкретной модели — с мгновенной оценкой рынка; для «любой модели» — просто топливо."""
    await state.set_state(None)
    data = await state.get_data()
    p = data.get("p")
    if not p or not p.get("make"):
        await show(msg, "⌛ Мастер устарел (бот перезапускался или начат другой поиск). Нажми «➕ Новый поиск».", None, edit)
        return
    if not p.get("model"):
        rows = [[btn(v, f"fu:{k}") for k, v in list(monitor.FUEL_RU.items())[:3]],
                [btn(v, f"fu:{k}") for k, v in list(monitor.FUEL_RU.items())[3:]] + [btn("🔀 Любое", "fu:*")],
                back_row("engine")]
        await show(msg, f"🚗 {html.escape(p['make_name'])}\n<b>Шаг 3. Топливо:</b>", markup(rows), edit)
        return
    key = f"{p.get('make')}|{p.get('model')}|{p.get('generation')}"
    market = data.get("market") if data.get("market_key") == key else None
    if market is None:  # анализ только один раз — при «Назад» берём из памяти
        await show(msg, f"⏳ Анализирую рынок <b>{html.escape(title_of(p))}</b> на Otomoto и OLX…", None, edit)
        edit = True
        try:
            market = await monitor.analyze_market(p)
        except Exception as e:
            log.exception("analyze failed")
            market = {"total": 0, "liq": 0, "median": None, "variants": []}
            await msg.answer(f"⚠️ Ошибка анализа: {html.escape(str(e))}")
        await state.update_data(market=market, market_key=key)
    rows = [[btn(f"{monitor.emoji(v['total'])} {i + 1}. {v['label']}", f"en:{i}")] for i, v in enumerate(market["variants"])]
    rows += [[btn("🔀 Любой мотор", "en:*")], back_row("engine")]
    await show(msg, monitor.market_text(title_of(p), market) + "\n\n<b>Шаг 4. Выбери мотор:</b>", markup(rows), edit)


async def scr_years(msg, state, edit=True):
    await state.set_state(NS.years)
    rows = [[btn(f"от {y}", f"yr:{y}") for y in (2008, 2010, 2012, 2014)],
            [btn(f"от {y}", f"yr:{y}") for y in (2016, 2018, 2020)] + [btn("⏭ Любой", "yr:*")], back_row("years")]
    await show(msg, "📅 <b>Шаг 5. Годы</b>: кнопка или текст, например <code>2014-2018</code>", markup(rows), edit)


async def scr_budget(msg, state, edit=True):
    await state.set_state(NS.budget)
    vals = (20000, 30000, 40000, 50000, 70000, 100000)
    rows = [[btn(f"до {v // 1000}k", f"bd:{v}") for v in vals[:3]], [btn(f"до {v // 1000}k", f"bd:{v}") for v in vals[3:]],
            [btn("⏭ Любой", "bd:*")], back_row("budget")]
    await show(msg, "💰 <b>Шаг 6. Бюджет</b> (цена продавца, zł): кнопка или текст <code>25000-45000</code>",
               markup(rows), edit)


async def scr_mileage(msg, state, edit=True):
    await state.set_state(None)
    rows = [[btn(f"до {v // 1000}k km", f"km:{v}") for v in (150000, 200000)],
            [btn(f"до {v // 1000}k km", f"km:{v}") for v in (250000, 300000)], [btn("⏭ Любой", "km:*")], back_row("mileage")]
    await show(msg, "🛣 <b>Шаг 7. Максимальный пробег:</b>", markup(rows), edit)


async def scr_gearbox(msg, state, edit=True):
    await state.set_state(None)
    rows = [[btn("механика", "gb:manual"), btn("автомат", "gb:automatic"), btn("⏭ Любая", "gb:*")], back_row("gearbox")]
    await show(msg, "⚙️ <b>Шаг 8. Коробка:</b>", markup(rows), edit)


async def scr_seller(msg, state, edit=True):
    await state.set_state(None)
    rows = [[btn("🏢 Только фирмы/перекупы", "sl:business")], [btn("👤 Только частники", "sl:private")],
            [btn("🔀 Все", "sl:all")], back_row("seller")]
    await show(msg, "🧾 <b>Шаг 9. Продавец:</b>", markup(rows), edit)


async def scr_summary(msg, state, edit=True):
    await state.set_state(None)
    p = await get_p(state)
    rows = [[btn("✅ Сохранить и запустить", "ns:save")], back_row("summary")]
    await show(msg, f"📝 <b>Поиск:</b>\n{html.escape(describe(p))}", markup(rows), edit)


SCREENS = {"make": scr_make, "model": scr_model, "gen": scr_gen, "engine": scr_engine, "years": scr_years,
           "budget": scr_budget, "mileage": scr_mileage, "gearbox": scr_gearbox, "seller": scr_seller,
           "summary": scr_summary}


async def prev_step(step, p):
    if step == "model":
        return "make"
    if step == "gen":
        return "model"
    if step == "engine":
        return "gen" if p.get("model") and await catalog.gens(p["make"], p["model"]) else "model"
    if step == "years":
        return "engine"
    return STEPS[STEPS.index(step) - 1]


@router.callback_query(F.data.startswith("bk:"))
async def go_back(c: CallbackQuery, state: FSMContext):
    step = c.data.split(":")[1]
    p = await get_p(state)
    if not p and step != "make":
        await c.answer("Мастер устарел — начни «➕ Новый поиск»", show_alert=True)
        return
    await SCREENS[await prev_step(step, p)](c.message, state)
    await c.answer()


@router.callback_query(F.data.startswith("pg:"))
async def paginate(c: CallbackQuery, state: FSMContext):
    _, prefix, page = c.data.split(":")
    if prefix == "mk":
        await scr_make(c.message, state, page=int(page))
    else:
        await scr_model(c.message, state, page=int(page))
    await c.answer()


# ---------- выбор на шагах ----------
@router.message(F.text == BTN_NEW)
@router.message(Command("new"))
async def new_search(m: Message, state: FSMContext):
    await state.clear()
    await state.update_data(p={})
    if not await catalog.makes():
        await m.answer("Не смог загрузить список марок с Otomoto, попробуй позже.")
        return
    await scr_make(m, state, edit=False)


@router.callback_query(F.data == "mktext")
async def make_text_ask(c: CallbackQuery, state: FSMContext):
    await state.set_state(NS.make_text)
    await c.message.answer("Напиши марку (например: skoda, тойота):")
    await c.answer()


@router.message(NS.make_text, ~F.text.in_(MENU_BUTTONS))
async def make_text(m: Message, state: FSMContext):
    q = (m.text or "").lower().strip()
    q = query_parser.MAKE_ALIAS.get(q, q)
    found = [x for x in await catalog.makes() if q in x["name"].lower() or q in x["id"]]
    if not found:
        await m.answer("Не нашёл такую марку, попробуй ещё раз:")
        return
    await scr_make(m, state, edit=False, items=found)


@router.callback_query(F.data.startswith("mk:"))
async def make_chosen(c: CallbackQuery, state: FSMContext):
    make = c.data.split(":", 1)[1]
    p = {"make": make, "make_name": await catalog.name("make", make)}
    await state.update_data(p=p)
    await scr_model(c.message, state)


@router.callback_query(F.data.startswith("md:"))
async def model_chosen(c: CallbackQuery, state: FSMContext):
    model = c.data.split(":", 1)[1]
    p = reset_after(await get_p(state), "make")
    if model != "*":
        p.update(model=model, model_name=await catalog.name("model", p["make"], model))
    await state.update_data(p=p)
    if model != "*" and await catalog.gens(p["make"], model):
        await scr_gen(c.message, state)
    else:
        await scr_engine(c.message, state)


@router.callback_query(F.data.startswith("gn:"))
async def gen_chosen(c: CallbackQuery, state: FSMContext):
    gen = c.data.split(":", 1)[1]
    p = reset_after(await get_p(state), "model")
    if gen != "*":
        p.update(generation=gen, gen_name=await catalog.name("gen", p["make"], p["model"], gen))
    await state.update_data(p=p)
    await scr_engine(c.message, state)


@router.callback_query(F.data.startswith("fu:"))
async def fuel_chosen(c: CallbackQuery, state: FSMContext):
    fu = c.data.split(":")[1]
    p = reset_after(await get_p(state), "gen")
    if fu != "*":
        p["fuel"] = fu
    await state.update_data(p=p)
    await scr_years(c.message, state)


@router.callback_query(F.data.startswith("en:"))
async def engine_chosen(c: CallbackQuery, state: FSMContext):
    idx = c.data.split(":")[1]
    data = await state.get_data()
    variants = (data.get("market") or {}).get("variants") or []
    if not data.get("p") or (idx != "*" and int(idx) >= len(variants)):
        await c.answer("Мастер устарел — нажми «➕ Новый поиск»", show_alert=True)
        return
    p = reset_after(data["p"], "gen")
    if idx != "*":
        v = variants[int(idx)]
        p.update(fuel=v["fuel"], power=v["power"] or None, engine_label=v["label"])
        if v["cap"]:
            p.update(cap_from=v["cap"] - 60, cap_to=v["cap"] + 60)
    await state.update_data(p=p)
    await scr_years(c.message, state)


def parse_range(text):
    t = (text or "").replace(" ", "").replace("k", "000").replace("к", "000").lower()
    if "-" in t:
        a, b = t.split("-", 1)
        return (int(a) if a.isdigit() else None), (int(b) if b.isdigit() else None)
    return (int(t), None) if t.isdigit() else (None, None)


@router.message(NS.years, ~F.text.in_(MENU_BUTTONS))
async def years_text(m: Message, state: FSMContext):
    a, b = parse_range(m.text)
    if not a and not b:
        await m.answer("Не понял. Пример: 2014-2018")
        return
    p = reset_after(await get_p(state), "engine")
    p.update(year_from=a, year_to=b)
    await state.update_data(p=p)
    await scr_budget(m, state, edit=False)


@router.callback_query(F.data.startswith("yr:"))
async def years_btn(c: CallbackQuery, state: FSMContext):
    v = c.data.split(":")[1]
    p = reset_after(await get_p(state), "engine")
    if v != "*":
        p["year_from"] = int(v)
    await state.update_data(p=p)
    await scr_budget(c.message, state)


@router.message(NS.budget, ~F.text.in_(MENU_BUTTONS))
async def budget_text(m: Message, state: FSMContext):
    a, b = parse_range(m.text)
    if not a and not b:
        await m.answer("Не понял. Пример: 25000-45000 или 40k")
        return
    if b is None:
        a, b = None, a  # «40000» = до 40000
    p = reset_after(await get_p(state), "years")
    p.update(price_from=a, price_to=b)
    await state.update_data(p=p)
    await scr_mileage(m, state, edit=False)


@router.callback_query(F.data.startswith("bd:"))
async def budget_btn(c: CallbackQuery, state: FSMContext):
    v = c.data.split(":")[1]
    p = reset_after(await get_p(state), "years")
    if v != "*":
        p["price_to"] = int(v)
    await state.update_data(p=p)
    await scr_mileage(c.message, state)


@router.callback_query(F.data.startswith("km:"))
async def mileage_btn(c: CallbackQuery, state: FSMContext):
    v = c.data.split(":")[1]
    p = reset_after(await get_p(state), "budget")
    if v != "*":
        p["mileage_to"] = int(v)
    await state.update_data(p=p)
    await scr_gearbox(c.message, state)


@router.callback_query(F.data.startswith("gb:"))
async def gearbox_btn(c: CallbackQuery, state: FSMContext):
    v = c.data.split(":")[1]
    p = reset_after(await get_p(state), "mileage")
    if v != "*":
        p["gearbox"] = v
    await state.update_data(p=p)
    await scr_seller(c.message, state)


@router.callback_query(F.data.startswith("sl:"))
async def seller_btn(c: CallbackQuery, state: FSMContext):
    p = await get_p(state)
    p["seller"] = c.data.split(":")[1]
    await state.update_data(p=p)
    await scr_summary(c.message, state)


def describe(p):
    parts = [title_of(p) or "любая марка"]
    if p.get("engine_label"):
        parts.append(p["engine_label"])
    if p.get("fuel") and monitor.FUEL_RU.get(p["fuel"]) not in (p.get("engine_label") or ""):
        parts.append(monitor.FUEL_RU.get(p["fuel"], p["fuel"]))
    if p.get("power") and "KM" not in (p.get("engine_label") or ""):
        parts.append(f"{p['power']} KM")
    if p.get("year_from") or p.get("year_to"):
        parts.append(f"{p.get('year_from') or '…'}–{p.get('year_to') or '…'} г")
    if p.get("price_to") or p.get("price_from"):
        parts.append(f"{(p.get('price_from') or 0) // 1000}–{(p['price_to'] // 1000) if p.get('price_to') else '…'}k zł")
    if p.get("mileage_to"):
        parts.append(f"до {p['mileage_to'] // 1000}k km")
    if p.get("gearbox"):
        parts.append(monitor.GEAR_RU.get(p["gearbox"], p["gearbox"]))
    parts.append({"business": "фирмы", "private": "частники", "all": "все продавцы"}[p.get("seller", "business")])
    return " · ".join(parts)


@router.callback_query(F.data == "ns:cancel")
async def ns_cancel(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.edit_text("Отменено.")


async def save_and_run(bot, chat_id, p):
    name = " ".join(x for x in (title_of(p), p.get("engine_label")) if x) or "Поиск"
    sid = await db.add_search(chat_id, name, p)
    asyncio.create_task(run_one(bot, chat_id, sid))
    return sid


@router.callback_query(F.data == "ns:save")
async def ns_save(c: CallbackQuery, state: FSMContext, bot: Bot):
    p = await get_p(state)
    if not p:
        await c.answer("Мастер устарел — начни заново", show_alert=True)
        return
    await state.clear()
    sid = await save_and_run(bot, c.message.chat.id, p)
    await c.message.edit_text(f"✅ Поиск #{sid} сохранён: {html.escape(describe(p))}\n⏳ Первая проверка…")


async def run_one(bot, chat_id, sid):
    s = await db.get_search(sid, chat_id)
    if not s:
        return
    async with monitor.run_lock:
        try:
            st = await monitor.run_search(bot, chat_id, s)
            await bot.send_message(chat_id, monitor.stats_text(s["name"], st))
        except Exception as e:
            log.exception("run failed")
            await bot.send_message(chat_id, f"⚠️ Ошибка проверки «{html.escape(s['name'])}»: {html.escape(str(e))}")


# ---------- мои поиски ----------
async def searches_view(user):
    ss = await db.list_searches(user)
    if not ss:
        return "Поисков пока нет. Жми «➕ Новый поиск» или скажи голосом, что ищешь.", None
    rows = []
    lines = ["<b>Твои поиски</b> (▶️ — работает, ⏸ — на паузе):"]
    for s in ss:
        icon = "▶️" if s["active"] else "⏸"
        lines.append(f"{icon} #{s['id']} {html.escape(describe(s['params']))}")
        rows.append([btn(f"{'⏸' if s['active'] else '▶️'} #{s['id']}", f"s:tog:{s['id']}"),
                     btn(f"⚡ #{s['id']}", f"s:run:{s['id']}"), btn(f"🗑 #{s['id']}", f"s:del:{s['id']}")])
    return "\n".join(lines), markup(rows)


@router.message(F.text == BTN_SEARCHES)
async def my_searches(m: Message):
    text, kb = await searches_view(m.from_user.id)
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("s:"))
async def search_action(c: CallbackQuery, bot: Bot):
    _, act, sid = c.data.split(":")
    sid, user = int(sid), c.from_user.id
    if not await db.get_search(sid, user):
        await c.answer("Это не твой поиск", show_alert=True)
        return
    if act == "tog":
        await db.toggle_search(sid, user)
    elif act == "del":
        await db.delete_search(sid, user)
    elif act == "run":
        await c.answer("Запускаю…")
        asyncio.create_task(run_one(bot, c.message.chat.id, sid))
        return
    text, kb = await searches_view(user)
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer()


@router.message(F.text == BTN_RUN)
async def run_now(m: Message, bot: Bot):
    ss = await db.list_searches(m.from_user.id, active_only=True)
    if not ss:
        await m.answer("Нет активных поисков.")
        return
    await m.answer(f"⏳ Проверяю {len(ss)} поиск(ов)…")
    for s in ss:
        await run_one(bot, m.chat.id, s["id"])


# ---------- обратная связь и обучение ----------
@router.callback_query(F.data.startswith("fb:"))
async def feedback(c: CallbackQuery):
    _, val, uid = c.data.split(":", 2)
    await db.set_feedback(c.from_user.id, uid, int(val))
    n = await (await learners.get(c.from_user.id)).retrain()
    left = max(0, MIN_LABELS - n)
    msg = "👍 Запомнил" if val == "1" else "👎 Запомнил"
    await c.answer(f"{msg}. " + (f"Ещё {left} оценок до включения обучения." if left else "Модель вкуса обновлена."))


# ---------- комплектация и вопросы продавцу ----------
@router.callback_query(F.data.startswith("eq:"))
async def equipment(c: CallbackQuery):
    uid = c.data.split(":", 1)[1]
    row = await db.get_listing(uid)
    if not row:
        await c.answer("Объявление уже удалено из базы", show_alert=True)
        return
    await c.answer("Смотрю объявление…")
    import json
    l = json.loads(row["data"])
    det = await details.fetch(l)
    eq_text, _ = details.equipment_text(det)
    flags = await db.cache_get(f"flags:{uid}", 90 * 86400) or []
    found = defects.find(f"{l.get('title', '')} {det.get('description') or l.get('description') or ''}")
    qs = details.questions(l, det, flags, found)
    text = (f"🚗 <b>{html.escape(l['title'][:80])}</b>\n\n{defects.detailed(found)}\n\n{eq_text}\n\n"
            f"❓ <b>Что спросить у продавца</b>\n" + "\n".join(f"{i}. {html.escape(q)}" for i, q in enumerate(qs, 1)))
    if len(text) > 4000:
        text = text[:3990] + "…"
    await c.message.answer(text, reply_to_message_id=c.message.message_id, disable_web_page_preview=True)


# ---------- статистика / настройки ----------
@router.message(F.text == BTN_STATS)
async def stats(m: Message):
    user = m.from_user.id
    st = await db.stats(user)
    learner = await learners.get(user)
    likes = learner.top_likes()
    ai_line = (f"{await db.get_setting('ai_used')}/{AI_LIMIT}" if ai._client else "выключен (нет ANTHROPIC_API_KEY)")
    txt = (f"📊 <b>Статистика</b> · v{VERSION}\nОбъявлений в базе: {st['total']} (OLX {st['olx'] or 0}, Otomoto {st['otomoto'] or 0})\n"
           f"Отправлено тебе: {st['sent'] or 0}\n👍 {st['likes'] or 0} · 👎 {st['dislikes'] or 0}\n"
           f"Обучение: {'✅ работает' if learner.trained else f'нужно ≥{MIN_LABELS} оценок (и 👍, и 👎)'}\n"
           f"ИИ-проверок: {ai_line}")
    if likes:
        txt += "\nТебе нравятся: " + ", ".join(n for n, _ in likes)
    if user == await owner_id():
        txt += f"\n👥 Пользователей: {len(await db.list_users())} — список /users"
    await m.answer(txt)


@router.message(Command("users"))
async def users_cmd(m: Message):
    if m.from_user.id != await owner_id():
        return
    lines = ["👥 <b>Кто пользуется ботом</b>"]
    for u in await db.list_users():
        name = html.escape(u["name"] or "") + (f" @{html.escape(u['username'])}" if u["username"] else "")
        lines.append(f"• {name} (id {u['id']}) — поисков {u['searches']}, получил {u['sent']}")
    await m.answer("\n".join(lines))


async def settings_view(user):
    g = db.get_user_setting
    iv, th, d1, d2 = await g(user, "interval"), await g(user, "threshold"), await g(user, "disc_min"), await g(user, "disc_max")
    ai_on = await db.get_setting("ai_on")
    quiet = await g(user, "quiet")
    ai_state = ("вкл" if ai_on else "выкл") if ai._client else "нет ключа"
    rows = [[btn(("• " if v == iv else "") + f"{v} мин", f"set:interval:{v}") for v in (15, 30, 60, 120)],
            [btn(("• " if v == th else "") + f"от {v}", f"set:threshold:{v}") for v in (40, 50, 60, 70)],
            [btn(("• " if (a, b) == (d1, d2) else "") + f"торг {a}–{b}%", f"set:disc:{a}-{b}")
             for a, b in ((15, 25), (20, 30), (25, 35))],
            [btn(("• " if q == quiet else "") + ("🔔 без тишины" if q == "off" else f"🌙 {q.replace('-', '–')}"), f"set:quiet:{q}")
             for q in ("off", "22-8", "23-7", "0-8")]]
    if user == await owner_id():
        rows.append([btn(f"🤖 ИИ: {ai_state}", "set:ai_on:toggle")])
    text = (f"⚙️ <b>Настройки</b>\nПроверка каждые <b>{iv} мин</b> · присылать от <b>{th}/100</b> · "
            f"торг <b>{d1}–{d2}%</b> · ИИ {ai_state}\n"
            + (f"🌙 Тихие часы <b>{quiet.replace('-', ':00–')}:00</b> — ночью не проверяю, утром пришлю всё накопленное"
               if quiet != "off" else "🔔 Тихих часов нет — присылаю круглосуточно"))
    return text, markup(rows)


@router.message(F.text == BTN_SETTINGS)
async def settings(m: Message):
    text, kb = await settings_view(m.from_user.id)
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("set:"))
async def settings_set(c: CallbackQuery):
    _, key, val = c.data.split(":")
    user = c.from_user.id
    if key == "disc":
        a, b = val.split("-")
        await db.set_user_setting(user, "disc_min", int(a))
        await db.set_user_setting(user, "disc_max", int(b))
    elif key == "ai_on":
        if user != await owner_id():
            await c.answer("ИИ включает только владелец бота", show_alert=True)
            return
        await db.set_setting("ai_on", 0 if await db.get_setting("ai_on") else 1)
    elif key == "quiet":
        await db.set_user_setting(user, "quiet", val)
    elif key in ("interval", "threshold"):
        await db.set_user_setting(user, key, int(val))
    text, kb = await settings_view(user)
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer("Сохранено")


# ---------- голосовые и текстовые запросы ----------
async def handle_query(m: Message, state: FSMContext, bot: Bot, text: str, heard: bool):
    data = await state.get_data()
    p = query_parser.merge(data.get("vq"), await query_parser.parse(text))
    said = f"🎙 Услышал: «{html.escape(text)}»\n" if heard else ""
    if not p.get("make"):
        await m.answer(f"{said}🤔 Не понял марку. Скажи, например: «фольксваген гольф дизель 2015–2018 до 40 тысяч».")
        return
    await state.update_data(vq=p)
    await m.answer(f"{said}🔎 Ищу: <b>{html.escape(describe(p))}</b>\n⏳ Смотрю OLX и Otomoto…")
    s = {"id": None, "name": "запрос", "params": p}
    async with monitor.run_lock:
        try:
            st = await monitor.run_search(bot, m.chat.id, s, preview=True)
        except Exception as e:
            log.exception("preview failed")
            await m.answer(f"⚠️ Ошибка поиска: {html.escape(str(e))}")
            return
    await db.log_search(m.from_user.id, "voice" if heard else "text", text, p, found=st["found"], sent=st["sent"])
    kb = markup([[btn("💾 Следить за этим поиском", "vq:save")],
                 [btn("✏️ Изменить через меню", "vq:edit")]])
    if st["sent"]:
        tail = (f"Показал {st['sent']} лучших из {st['found']}. Выбери понравившиеся 👍 — "
                f"или уточни голосом («а теперь автомат», «до 50 тысяч»).")
    else:
        rej = ", ".join(f"{k}: {v}" for k, v in st["rejected"].most_common(3)) or "—"
        tail = f"Ничего подходящего из {st['found']} (отсеяно: {html.escape(rej)}). Попробуй расширить запрос."
    await m.answer(tail, reply_markup=kb)


@router.callback_query(F.data == "vq:save")
async def vq_save(c: CallbackQuery, state: FSMContext, bot: Bot):
    p = (await state.get_data()).get("vq")
    if not p:
        await c.answer("Запрос устарел", show_alert=True)
        return
    sid = await db.add_search(c.from_user.id, " ".join(x for x in (title_of(p), p.get("engine_label")) if x) or "Поиск", p)
    await c.message.edit_text(f"✅ Поиск #{sid} сохранён: {html.escape(describe(p))}\nБуду присылать новые варианты.")


@router.callback_query(F.data == "vq:edit")
async def vq_edit(c: CallbackQuery, state: FSMContext):
    p = (await state.get_data()).get("vq")
    if not p:
        await c.answer("Запрос устарел", show_alert=True)
        return
    await state.update_data(p=dict(p))
    await scr_summary(c.message, state, edit=False)
    await c.answer()


@router.message(F.voice | F.audio)
async def voice_msg(m: Message, state: FSMContext, bot: Bot):
    note = None if voice.model_ready() else await m.answer(
        "🎙 Распознаю… (первый раз загружаю модель распознавания ~500 МБ, это 1–3 минуты)")
    f = m.voice or m.audio
    buf = io.BytesIO()
    await bot.download(f, destination=buf)
    try:
        text = await voice.transcribe(buf.getvalue())
    except Exception as e:
        log.exception("voice failed")
        await m.answer(f"⚠️ Не смог распознать голос: {html.escape(str(e))}")
        return
    if note:
        await note.delete()
    if not text:
        await m.answer("🎙 Ничего не расслышал, повтори, пожалуйста.")
        return
    await state.set_state(None)
    await handle_query(m, state, bot, text, heard=True)


@router.message(StateFilter(None), F.text, ~F.text.startswith("/"), ~F.text.in_(MENU_BUTTONS))
async def text_query(m: Message, state: FSMContext, bot: Bot):
    await handle_query(m, state, bot, m.text, heard=False)


# ---------- проверка по расписанию ----------
async def scheduler(bot: Bot):
    await asyncio.sleep(10)
    while True:
        for s in await db.list_searches(active_only=True):
            user = s["user_id"]
            if not user:
                continue
            interval = int(await db.get_user_setting(user, "interval")) * 60
            if s["last_run"] and time.time() - s["last_run"] < interval:
                continue
            if in_quiet(await db.get_user_setting(user, "quiet")):
                continue  # ночью не будим: новые объявления останутся непроверенными и придут утром
            async with monitor.run_lock:
                try:
                    st = await monitor.run_search(bot, user, s)
                    log.info("user %s search %s: %s", user, s["id"], st)
                except TelegramForbiddenError:
                    log.info("user %s blocked the bot — pausing search %s", user, s["id"])
                    await db.toggle_search(s["id"], user)
                except Exception:
                    log.exception("scheduled run failed")
        await garage.send_reminders(bot)
        await asyncio.sleep(60)


_known = set()


async def register_user(handler, event, data):
    """Любой, кто пишет боту, попадает в список пользователей (даже если не нажимал /start)."""
    u = data.get("event_from_user")
    if u and u.id not in _known:
        _known.add(u.id)
        await db.add_user(u.id, u.full_name, u.username)
    return await handler(event, data)


async def on_error(event: ErrorEvent):
    """Ошибка в обработчике: пишем в лог, а человеку — понятное сообщение вместо «вечных часиков» на кнопке."""
    log.error("handler failed: %r", event.exception, exc_info=event.exception)
    u = event.update
    try:
        if u.callback_query:
            await u.callback_query.answer("⚠️ Кнопка устарела или что-то пошло не так. Начни заново из меню.",
                                          show_alert=True)
        elif u.message:
            await u.message.answer("⚠️ Что-то пошло не так. Попробуй ещё раз или начни из меню.")
    except Exception:
        pass
    return True


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN в файле .env — создай бота у @BotFather и впиши токен.")
    await db.init()
    await catalog.get()
    log.info("carbot v%s", VERSION)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    from aiogram.types import BotCommand
    await bot.set_my_commands([BotCommand(command="start", description="Главное меню"),
                               BotCommand(command="new", description="Новый поиск"),
                               BotCommand(command="garage", description="Гараж: избранное и сделки"),
                               BotCommand(command="market", description="Аналитика рынка"),
                               BotCommand(command="version", description=f"Версия {VERSION} и что нового")])
    dp = Dispatcher()
    dp.update.outer_middleware(register_user)
    dp.errors.register(on_error)
    dp.include_router(garage.router)
    dp.include_router(analytics.router)
    dp.include_router(router)
    asyncio.create_task(scheduler(bot))
    try:
        await dp.start_polling(bot)
    finally:
        await db.close()
