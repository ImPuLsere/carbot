"""🚗 Гараж — учёт сделок: избранное, статусы, покупка/расходы/продажа, прибыль, напоминания,
сравнение машин, отчёт и готовый текст объявления на продажу."""
import html
import json
import re
import statistics
import time
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import catalog
import db
import details
import scoring
from scoring import money
from ui import BTN_GARAGE, MENU_BUTTONS, btn, ddmm, markup, parse_money, split_price

router = Router()

STATUSES = [("fav", "⭐", "Избранное"), ("call", "📞", "Звонил"), ("seen", "👀", "Смотрел"),
            ("bargain", "🤝", "Торгуюсь"), ("bought", "🚗", "Купил"), ("selling", "🏷", "Продаю"),
            ("sold", "✅", "Продал"), ("drop", "❌", "Отказ")]
ST = {k: (e, n) for k, e, n in STATUSES}
ACTIVE = ["fav", "call", "seen", "bargain", "bought", "selling"]
OWNED = ("bought", "selling")  # машина уже моя — в неё вложены деньги


class GS(StatesGroup):
    input = State()


def profit(d):
    """(прибыль, это прогноз?) — прогноз считается по рыночной цене, пока машина не продана."""
    if not d["buy_price"]:
        return None, False
    if d["sell_price"]:
        return d["sell_price"] - d["buy_price"] - (d["costs"] or 0), False
    if d["market"]:
        return d["market"] - d["buy_price"] - (d["costs"] or 0), True
    return None, False


def days_held(d):
    if not d["bought_at"]:
        return None
    return int(((d["sold_at"] or time.time()) - d["bought_at"]) // 86400)


# ---------- добавление ----------
async def add_from_listing(user, uid, status="fav"):
    row = await db.get_listing(uid)
    if not row:
        return None, False
    l = json.loads(row["data"])
    _, median, _ = await scoring.price_vs_market(l)
    return await db.add_deal(user, uid=uid, title=l["title"][:90], url=l.get("url"), make=l.get("make"),
                             model=l.get("model"), year=l.get("year"), status=status, ask_price=l.get("price"),
                             market=int(median) if median else None)


@router.callback_query(F.data.startswith("gr:add:"))
async def add_offer(c: CallbackQuery):
    did, new = await add_from_listing(c.from_user.id, c.data.split(":", 2)[2])
    if did is None:
        await c.answer("Объявление уже удалено из базы", show_alert=True)
        return
    await c.answer(f"⭐ Добавил в гараж (#{did})" if new else f"Уже в гараже (#{did})")


# ---------- главный экран ----------
async def home_view(user):
    deals = await db.list_deals(user)
    active = [d for d in deals if d["status"] in ACTIVE]
    if not deals:
        return ("🚗 <b>Гараж пуст</b>\nЖми «⭐ В гараж» под предложением или добавь свою машину вручную.",
                markup([[btn("➕ Добавить свою машину", "gr:new")]]))
    invested = sum((d["buy_price"] or 0) + (d["costs"] or 0) for d in deals if d["status"] in OWNED)
    counts = " · ".join(f"{ST[k][0]}{sum(1 for d in deals if d['status'] == k)}" for k, _, _ in STATUSES
                        if any(d["status"] == k for d in deals))
    lines = [f"🚗 <b>Гараж</b>  {counts}"]
    if invested:
        lines.append(f"💼 В машинах сейчас: <b>{money(invested)}</b>")
    rows = []
    order = {k: i for i, k in enumerate(ACTIVE)}
    for d in sorted(active, key=lambda d: (order[d["status"]], -d["updated"]))[:20]:
        price = d["buy_price"] or d["ask_price"]
        rows.append([btn(f"{ST[d['status']][0]} {d['title'][:34]} · {money(price) if price else '—'}", f"gr:o:{d['id']}")])
    if not active:
        lines.append("Активных машин нет.")
    rows += [[btn("➕ Своя машина", "gr:new"), btn("⚖️ Сравнить", "gr:cmp")],
             [btn("📈 Отчёт", "gr:rep"), btn("📁 Архив", "gr:arc")]]
    return "\n".join(lines), markup(rows)


@router.message(F.text == BTN_GARAGE)
@router.message(Command("garage"))
async def garage(m: Message, state: FSMContext):
    await state.set_state(None)
    text, kb = await home_view(m.from_user.id)
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data == "gr:home")
async def garage_home(c: CallbackQuery, state: FSMContext):
    await state.set_state(None)
    text, kb = await home_view(c.from_user.id)
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer()


@router.callback_query(F.data == "gr:arc")
async def archive(c: CallbackQuery):
    deals = await db.list_deals(c.from_user.id, ("sold", "drop"))
    rows = [[btn(f"{ST[d['status']][0]} {d['title'][:34]}" +
                 (f" · {profit(d)[0]:+,} zł".replace(",", " ") if profit(d)[0] is not None else ""), f"gr:o:{d['id']}")]
            for d in deals[:30]]
    await c.message.edit_text("📁 <b>Архив</b> (проданные и отказы):" if deals else "📁 Архив пуст.",
                              reply_markup=markup(rows + [[btn("⬅️ Гараж", "gr:home")]]))
    await c.answer()


# ---------- карточка машины ----------
def card_text(d):
    e, n = ST[d["status"]]
    title = (f'<a href="{html.escape(d["url"])}">{html.escape(d["title"])}</a>' if d["url"]
             else f"<b>{html.escape(d['title'])}</b>")
    lines = [f"{title}", f"Статус: {e} <b>{n}</b> · в гараже с {ddmm(d['created'])}"]
    if d["ask_price"] or d["market"]:
        lines.append(f"🏷 Цена продавца: {money(d['ask_price']) if d['ask_price'] else '—'} · "
                     f"рынок ≈ {money(d['market']) if d['market'] else '—'}")
    if d["buy_price"]:
        lines.append(f"💰 Купил: <b>{money(d['buy_price'])}</b> ({ddmm(d['bought_at'])})"
                     + (f" · 🔧 расходы {money(d['costs'])}" if d["costs"] else ""))
    if d["sell_price"]:
        lines.append(f"✅ Продал: <b>{money(d['sell_price'])}</b> ({ddmm(d['sold_at'])})")
    p, forecast = profit(d)
    if p is not None:
        lines.append(f"{'📊 Прогноз прибыли (по рынку)' if forecast else '💵 Прибыль'}: <b>{p:+,} zł</b>".replace(",", " "))
    dh = days_held(d)
    if dh is not None:
        lines.append(f"⏱ {'Держал' if d['sold_at'] else 'Стоит у меня'}: {dh} дн.")
    if d["remind_at"]:
        lines.append(f"⏰ Напомню {datetime.fromtimestamp(d['remind_at']):%d.%m %H:%M}"
                     + (f": {html.escape(d['remind_text'])}" if d["remind_text"] else ""))
    if d["notes"]:
        notes = d["notes"].strip().split("\n")[-6:]
        lines.append("📝 " + "\n📝 ".join(html.escape(x) for x in notes))
    return "\n".join(lines)


def card_kb(d):
    i = d["id"]
    st = [btn(("• " if k == d["status"] else "") + e, f"gr:st:{i}:{k}") for k, e, _ in STATUSES]
    return markup([
        st[:4], st[4:],
        [btn("💰 Купил за…", f"gr:in:buy:{i}"), btn("🔧 Расход", f"gr:in:cost:{i}"), btn("✅ Продал за…", f"gr:in:sell:{i}")],
        [btn("⏰ Напомнить", f"gr:rm:{i}"), btn("📝 Заметка", f"gr:in:note:{i}"), btn("✏️ Цена рынка", f"gr:in:market:{i}")],
        [btn("📄 Объявление на продажу", f"gr:ad:{i}")],
        [btn("🔗 Открыть", url=d["url"]) if d["url"] else None, btn("🗑 Удалить", f"gr:del:{i}")],
        [btn("⬅️ Гараж", "gr:home")],
    ])


async def show_card(msg: Message, d, edit=True):
    text, kb = card_text(d), card_kb(d)
    if edit:
        try:
            await msg.edit_text(text, reply_markup=kb, disable_web_page_preview=True)
            return
        except Exception:
            pass
    await msg.answer(text, reply_markup=kb, disable_web_page_preview=True)


async def deal_or_alert(c: CallbackQuery, did):
    d = await db.get_deal(int(did), c.from_user.id)
    if not d:
        await c.answer("Этой машины уже нет в гараже", show_alert=True)
    return d


@router.callback_query(F.data.startswith("gr:o:"))
async def open_card(c: CallbackQuery, state: FSMContext):
    await state.set_state(None)
    d = await deal_or_alert(c, c.data.split(":")[2])
    if d:
        await show_card(c.message, d, edit=not c.message.photo)
        await c.answer()


@router.callback_query(F.data.startswith("gr:st:"))
async def set_status(c: CallbackQuery, state: FSMContext):
    _, _, did, st = c.data.split(":")
    d = await deal_or_alert(c, did)
    if not d:
        return
    # купил/продал без суммы — сначала спросим сумму
    if st == "bought" and not d["buy_price"]:
        return await ask_input(c, state, "buy", d)
    if st == "sold" and not d["sell_price"]:
        return await ask_input(c, state, "sell", d)
    await db.update_deal(d["id"], c.from_user.id, status=st)
    await show_card(c.message, await db.get_deal(d["id"], c.from_user.id))
    await c.answer(f"{ST[st][0]} {ST[st][1]}")


@router.callback_query(F.data.startswith("gr:del:"))
async def delete(c: CallbackQuery):
    did = c.data.split(":")[2]
    if c.data.endswith(":yes"):
        await db.delete_deal(int(did), c.from_user.id)
        text, kb = await home_view(c.from_user.id)
        await c.message.edit_text(text, reply_markup=kb)
        await c.answer("Удалил")
        return
    await c.message.edit_reply_markup(reply_markup=markup([[btn("🗑 Да, удалить", f"gr:del:{did}:yes"),
                                                            btn("Отмена", f"gr:o:{did}")]]))
    await c.answer()


# ---------- ввод сумм и заметок ----------
PROMPTS = {
    "buy": "💰 За сколько купил? Например: <code>31500</code> или <code>31,5k</code>",
    "sell": "✅ За сколько продал? Например: <code>38900</code>",
    "cost": "🔧 Расход: сумма и на что. Например: <code>1200 тормоза и масло</code>",
    "note": "📝 Напиши заметку (например, что сказал продавец):",
    "market": "✏️ Сколько стоит такая машина на рынке, по-твоему? Например: <code>39000</code>",
    "remind": "⏰ Когда напомнить и о чём? Например: <code>18:30 перезвонить</code> или <code>02.12 10:00 смотреть машину</code>",
    "new": "➕ Напиши машину, а в конце можно указать цену: <code>Golf VII 2016 1.6 TDI 32000</code>",
}


async def ask_input(c: CallbackQuery, state: FSMContext, field, d=None):
    await state.set_state(GS.input)
    await state.update_data(gr_field=field, gr_id=d["id"] if d else None)
    back = f"gr:o:{d['id']}" if d else "gr:home"
    await c.message.answer(PROMPTS[field], reply_markup=markup([[btn("❌ Отмена", back)]]))
    await c.answer()


@router.callback_query(F.data.startswith("gr:in:"))
async def input_btn(c: CallbackQuery, state: FSMContext):
    _, _, field, did = c.data.split(":")
    d = await deal_or_alert(c, did)
    if d:
        await ask_input(c, state, field, d)


@router.callback_query(F.data == "gr:new")
async def new_btn(c: CallbackQuery, state: FSMContext):
    await ask_input(c, state, "new")


TIME_RE = re.compile(r"(?:(\d{1,2})[./](\d{1,2})\s+)?(\d{1,2})[:.](\d{2})")


def parse_when(text):
    """«18:30 перезвонить», «02.12 10:00 смотреть» → (timestamp, текст)."""
    m = TIME_RE.search(text)
    if not m:
        return None, text
    now = datetime.now()
    day, mon, hh, mm = m.groups()
    try:
        when = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        if day:
            when = when.replace(day=int(day), month=int(mon))
            if when < now:
                when = when.replace(year=now.year + 1)
        elif when < now:
            when += timedelta(days=1)
    except ValueError:
        return None, text
    return when.timestamp(), (text[:m.start()] + text[m.end():]).strip(" ,.-—")


@router.message(GS.input, F.text, ~F.text.in_(MENU_BUTTONS))
async def input_text(m: Message, state: FSMContext):
    data = await state.get_data()
    field, did, user, t = data.get("gr_field"), data.get("gr_id"), m.from_user.id, m.text.strip()
    if field == "new":
        title, price = split_price(t)
        year = re.search(r"\b(19[89]\d|20[0-3]\d)\b", title)
        did, _ = await db.add_deal(user, title=title[:90], status="fav", ask_price=price,
                                   year=int(year.group()) if year else None)
        await state.set_state(None)
        await show_card(m, await db.get_deal(did, user), edit=False)
        return
    d = await db.get_deal(did, user) if did else None
    if not d:
        await state.set_state(None)
        await m.answer("Эта машина уже удалена из гаража.")
        return
    upd = {}
    if field in ("buy", "sell", "market", "cost"):
        amount, rest = parse_money(t)
        if not amount or amount < 1:
            await m.answer("Не понял сумму, напиши числом, например <code>32000</code>")
            return
        if field == "buy":
            upd = {"buy_price": amount, "status": "bought", "bought_at": d["bought_at"] or time.time()}
        elif field == "sell":
            upd = {"sell_price": amount, "status": "sold", "sold_at": time.time()}
            if not d["buy_price"]:
                await m.answer("ℹ️ Цена покупки не указана — прибыль не посчитаю. Нажми «💰 Купил за…».")
        elif field == "market":
            upd = {"market": amount}
        else:
            upd = {"costs": (d["costs"] or 0) + amount,
                   "notes": (d["notes"] or "") + f"\n{ddmm(time.time())} 🔧 {amount} zł {rest}".rstrip()}
    elif field == "note":
        upd = {"notes": (d["notes"] or "") + f"\n{ddmm(time.time())} {t}"}
    elif field == "remind":
        when, what = parse_when(t)
        if not when:
            await m.answer("Не понял время. Пример: <code>18:30 перезвонить</code>")
            return
        upd = {"remind_at": when, "remind_text": what[:200]}
    await db.update_deal(d["id"], user, **upd)
    await state.set_state(None)
    await show_card(m, await db.get_deal(d["id"], user), edit=False)


# ---------- напоминания ----------
@router.callback_query(F.data.startswith("gr:rm:"))
async def remind_menu(c: CallbackQuery):
    did = c.data.split(":")[2]
    rows = [[btn("через 1 ч", f"gr:rs:{did}:1h"), btn("через 3 ч", f"gr:rs:{did}:3h")],
            [btn("завтра 10:00", f"gr:rs:{did}:t10"), btn("послезавтра 10:00", f"gr:rs:{did}:a10")],
            [btn("✍️ Своё время и текст", f"gr:in:remind:{did}")],
            [btn("🔕 Убрать", f"gr:rs:{did}:off"), btn("⬅️ Назад", f"gr:o:{did}")]]
    await c.message.edit_reply_markup(reply_markup=markup(rows))
    await c.answer()


@router.callback_query(F.data.startswith("gr:rs:"))
async def remind_set(c: CallbackQuery):
    _, _, did, code = c.data.split(":")
    d = await deal_or_alert(c, did)
    if not d:
        return
    now = datetime.now()
    when = {"1h": now + timedelta(hours=1), "3h": now + timedelta(hours=3),
            "t10": (now + timedelta(days=1)).replace(hour=10, minute=0, second=0),
            "a10": (now + timedelta(days=2)).replace(hour=10, minute=0, second=0)}.get(code)
    await db.update_deal(d["id"], c.from_user.id, remind_at=when.timestamp() if when else None,
                         remind_text=d["remind_text"] if when else None)
    await show_card(c.message, await db.get_deal(d["id"], c.from_user.id))
    await c.answer(f"⏰ Напомню {when:%d.%m %H:%M}" if when else "Напоминание убрано")


async def send_reminders(bot: Bot):
    for d in await db.due_reminders(time.time()):
        await db.update_deal(d["id"], d["user_id"], remind_at=None)
        e, n = ST[d["status"]]
        try:
            await bot.send_message(d["user_id"], f"⏰ <b>Напоминание</b>: {html.escape(d['remind_text'] or 'проверь машину')}\n"
                                                 f"{e} {html.escape(d['title'])}",
                                   reply_markup=markup([[btn("📂 Открыть карточку", f"gr:o:{d['id']}")]]))
        except Exception:
            pass


# ---------- сравнение ----------
@router.callback_query(F.data == "gr:cmp")
async def compare_menu(c: CallbackQuery, state: FSMContext):
    await state.update_data(gr_cmp=[])
    await compare_pick(c, state)


async def compare_pick(c: CallbackQuery, state: FSMContext):
    chosen = (await state.get_data()).get("gr_cmp", [])
    deals = [d for d in await db.list_deals(c.from_user.id, ACTIVE)][:15]
    if len(deals) < 2:
        await c.answer("Нужно хотя бы 2 машины в гараже", show_alert=True)
        return
    rows = [[btn(("✅ " if d["id"] in chosen else "▫️ ") + d["title"][:40], f"gr:cp:{d['id']}")] for d in deals]
    rows.append([btn(f"⚖️ Сравнить ({len(chosen)})", "gr:cgo"), btn("⬅️ Гараж", "gr:home")])
    await c.message.edit_text("⚖️ Выбери 2–3 машины для сравнения:", reply_markup=markup(rows))
    await c.answer()


@router.callback_query(F.data.startswith("gr:cp:"))
async def compare_toggle(c: CallbackQuery, state: FSMContext):
    did = int(c.data.split(":")[2])
    chosen = (await state.get_data()).get("gr_cmp", [])
    if did in chosen:
        chosen.remove(did)
    elif len(chosen) < 3:
        chosen.append(did)
    else:
        await c.answer("Максимум 3", show_alert=True)
        return
    await state.update_data(gr_cmp=chosen)
    await compare_pick(c, state)


NUM = ["1️⃣", "2️⃣", "3️⃣"]


@router.callback_query(F.data == "gr:cgo")
async def compare_go(c: CallbackQuery, state: FSMContext):
    ids = (await state.get_data()).get("gr_cmp", [])
    if len(ids) < 2:
        await c.answer("Выбери хотя бы 2", show_alert=True)
        return
    await c.answer("Сравниваю…")
    cars = []
    for did in ids:
        d = await db.get_deal(did, c.from_user.id)
        if not d:
            continue
        row = await db.get_listing(d["uid"]) if d["uid"] else None
        l = json.loads(row["data"]) if row else {}
        det = await details.fetch(l) if l else {"equipment": {}}
        _, keys = details.equipment_text(det)
        price = d["buy_price"] or d["ask_price"] or l.get("price")
        km_year = (l["mileage"] / max(1, datetime.now().year + 0.5 - l["year"])) if l.get("mileage") and l.get("year") else None
        cars.append({"d": d, "l": l, "price": price, "keys": keys if det["equipment"] else None, "kmy": km_year,
                     "vs": (price - d["market"]) / d["market"] if price and d["market"] else None})
    lines = ["⚖️ <b>Сравнение</b>"]
    for i, x in enumerate(cars):
        lines.append(f"{NUM[i]} {html.escape(x['d']['title'][:60])}")

    def row(label, vals, best=None):
        lines.append(f"\n<b>{label}</b>")
        for i, v in enumerate(vals):
            mark = " 🏆" if best is not None and i == best else ""
            lines.append(f"{NUM[i]} {v}{mark}")

    def best_of(vals, low=True):
        ok = [(v, i) for i, v in enumerate(vals) if v is not None]
        return (min(ok) if low else max(ok))[1] if len(ok) > 1 else None

    row("💰 Цена", [money(x["price"]) if x["price"] else "—" for x in cars], best_of([x["price"] for x in cars]))
    row("📊 К рынку", [f"{x['vs'] * 100:+.0f}%" if x["vs"] is not None else "—" for x in cars], best_of([x["vs"] for x in cars]))
    row("📅 Год · 🛣 Пробег", [f"{x['l'].get('year') or x['d']['year'] or '—'} · "
                               + (f"{x['l']['mileage'] // 1000}k km" if x["l"].get("mileage") else "—") for x in cars],
        best_of([x["kmy"] for x in cars]))
    row("⚙️ Мотор", [html.escape(" ".join(str(v) for v in (
        f"{x['l']['capacity'] / 1000:.1f}" if x["l"].get("capacity") else None, x["l"].get("fuel"),
        f"{x['l']['power']} KM" if x["l"].get("power") else None, x["l"].get("gearbox")) if v)) or "—" for x in cars])
    row("🧰 Ключевых опций", [str(x["keys"]) if x["keys"] is not None else "—" for x in cars],
        best_of([x["keys"] for x in cars], low=False))
    row("📍 Продавец", [html.escape(" · ".join(v for v in (x["l"].get("seller_name"), x["l"].get("city")) if v) or "—")
                       for x in cars])
    lines.append("\n🏆 — лучший по строке (пробег сравнивается в км/год)")
    await c.message.edit_text("\n".join(lines), reply_markup=markup([[btn("⬅️ Гараж", "gr:home")]]))


# ---------- отчёт ----------
def _period_report(title, sold, bought):
    if not sold and not bought:
        return f"<b>{title}</b>: сделок нет"
    lines = [f"<b>{title}</b>", f"🚗 Куплено: {len(bought)} · ✅ Продано: {len(sold)}"]
    profits = [(profit(d)[0], d) for d in sold if profit(d)[0] is not None]
    if profits:
        total = sum(p for p, _ in profits)
        lines.append(f"💵 Прибыль: <b>{total:+,} zł</b> · в среднем {total // len(profits):+,} zł с машины".replace(",", " "))
        days = [days_held(d) for _, d in profits if days_held(d) is not None]
        if days:
            lines.append(f"⏱ Продаю в среднем за {statistics.mean(days):.0f} дн.")
        best, worst = max(profits, key=lambda x: x[0]), min(profits, key=lambda x: x[0])
        lines.append(f"🏆 Лучшая: {html.escape(best[1]['title'][:40])} ({best[0]:+,} zł)".replace(",", " "))
        if len(profits) > 1:
            lines.append(f"📉 Худшая: {html.escape(worst[1]['title'][:40])} ({worst[0]:+,} zł)".replace(",", " "))
    return "\n".join(lines)


@router.callback_query(F.data == "gr:rep")
async def report(c: CallbackQuery):
    deals = await db.list_deals(c.from_user.id)
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0).timestamp()
    sold = [d for d in deals if d["status"] == "sold"]
    bought = [d for d in deals if d["bought_at"]]
    parts = ["📈 <b>Отчёт</b>\n",
             _period_report(f"{datetime.now():%m.%Y}", [d for d in sold if (d["sold_at"] or 0) >= month_start],
                            [d for d in bought if d["bought_at"] >= month_start]),
             "", _period_report("Всё время", sold, bought)]
    stock = [d for d in deals if d["status"] in OWNED]
    if stock:
        inv = sum((d["buy_price"] or 0) + (d["costs"] or 0) for d in stock)
        fc = sum(p for p, f in (profit(d) for d in stock) if p is not None)
        parts.append(f"\n💼 Сейчас в машинах: {len(stock)} шт · вложено {money(inv)} · прогноз {fc:+,} zł".replace(",", " "))
    by_model = {}
    for d in sold:
        p = profit(d)[0]
        if p is not None and d["make"]:
            mdl = await catalog.name('model', d['make'], d['model']) if d['model'] else ''
            key = f"{await catalog.name('make', d['make'])} {mdl}".strip()
            by_model.setdefault(key, []).append(p)
    if by_model:
        top = sorted(by_model.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))[:5]
        parts.append("\n<b>Выгоднее всего</b>\n" + "\n".join(
            f"• {html.escape(k)}: {sum(v) // len(v):+,} zł в среднем ({len(v)} шт)".replace(",", " ") for k, v in top))
    await c.message.edit_text("\n".join(parts), reply_markup=markup([[btn("⬅️ Гараж", "gr:home")]]))
    await c.answer()


# ---------- текст объявления на продажу ----------
FUEL_PL = {"petrol": "Benzyna", "diesel": "Diesel", "lpg": "Benzyna+LPG", "hybrid": "Hybryda", "electric": "Elektryczny"}
GEAR_PL = {"manual": "manualna", "automatic": "automatyczna"}


@router.callback_query(F.data.startswith("gr:ad:"))
async def sale_ad(c: CallbackQuery):
    d = await deal_or_alert(c, c.data.split(":")[2])
    if not d:
        return
    await c.answer("Готовлю текст…")
    row = await db.get_listing(d["uid"]) if d["uid"] else None
    l = json.loads(row["data"]) if row else {}
    det = await details.fetch(l) if l else {}
    make = await catalog.name("make", l.get("make") or d["make"]) if (l.get("make") or d["make"]) else ""
    model = l.get("model") or d["model"] or ""
    model = (await catalog.name("model", l.get("make") or d["make"], model)) if model and make else model
    year = l.get("year") or d["year"]
    eng = ", ".join(x for x in (f"{l['capacity'] / 1000:.1f}" if l.get("capacity") else None,
                                f"{l['power']} KM" if l.get("power") else None, FUEL_PL.get(l.get("fuel"))) if x)
    title = " ".join(str(x) for x in (make, model, l.get("version") or "", year or "") if x).strip() or d["title"]
    # цена: рынок минус ~2% — чтобы объявление было в первой половине выдачи, но с запасом на торг
    target = d["market"] or l.get("price")
    ask = int(round(target * 0.98 / 500) * 500) if target else None
    lines = [f"{title}", ""]
    if year:
        lines.append(f"• Rok produkcji: {year}")
    if l.get("mileage"):
        lines.append(f"• Przebieg: {l['mileage']:,} km".replace(",", " "))
    if eng:
        lines.append(f"• Silnik: {eng}")
    if l.get("gearbox") in GEAR_PL:
        lines.append(f"• Skrzynia biegów: {GEAR_PL[l['gearbox']]}")
    lines += ["• Zarejestrowany w Polsce, opłacony", "• Bezwypadkowy, w pełni sprawny", ""]
    eq = [x for x in det.get("equipment_pl", []) if x][:30]
    if eq:
        lines += ["Wyposażenie:", ", ".join(eq) + ".", ""]
    lines += ["Samochód zadbany, gotowy do jazdy. Zapraszam na jazdę próbną i sprawdzenie w dowolnej stacji "
              "diagnostycznej lub ASO.", "Możliwość pomocy w załatwieniu finansowania.",
              "Faktura VAT marża / umowa kupna-sprzedaży.", ""]
    if ask:
        lines.append(f"Cena: {ask:,} zł (do negocjacji)".replace(",", " "))
    text = "\n".join(lines)
    note = (f"\n💡 Цена {money(ask)} — это рынок −2%: выше остальных в поиске, но с запасом на торг."
            if ask else "\n💡 Цены рынка нет — нажми «✏️ Цена рынка» в карточке.")
    if not eq:
        note += "\n⚠️ Комплектацию не нашёл — допиши опции сам."
    await c.message.answer(f"📄 <b>Объявление на продажу</b> (нажми на текст, чтобы скопировать):\n"
                           f"<pre>{html.escape(text)}</pre>{note}", reply_markup=markup([[btn("⬅️ Карточка", f"gr:o:{d['id']}")]]))
