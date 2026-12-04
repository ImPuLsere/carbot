"""📈 Рынок — аналитика по общей базе объявлений (её пополняют поиски всех пользователей):
горячие модели, цены модели по неделям и годам, рейтинг продавцов-перекупов."""
import html
import json
import statistics
import time
from collections import defaultdict
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

import catalog
import db
from scoring import clamp, emoji, money
from ui import BTN_MARKET, btn, markup

router = Router()
DAY = 86400
BARS = "▁▂▃▄▅▆▇█"
NOTE = "\nℹ️ Считаю по объявлениям, которые бот уже видел. Чем дольше работает — тем точнее."


def _ts(iso):
    try:
        return datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


async def _rows(days=60):
    return await db.fetchall(
        "SELECT uid, make, model, year, mileage, price, business, created_at, first_seen, last_seen, data "
        "FROM listings WHERE make IS NOT NULL AND model IS NOT NULL AND price>1000 AND last_seen>?",
        (time.time() - days * DAY,))


async def _label(make, model):
    return f"{await catalog.name('make', make)} {await catalog.name('model', make, model)}"


def _gone(rows):
    """Объявление «ушло» (продано/снято), если модель потом ещё сканировали, а его уже не было."""
    last_scan = max(r["last_seen"] for r in rows)
    return [r for r in rows if r["last_seen"] < last_scan - DAY]


# ---------- меню ----------
MENU = markup([[btn("🔥 Горячие модели", "an:hot")], [btn("📉 Цены по модели", "an:tr")],
               [btn("🏢 Рейтинг продавцов", "an:dl")]])


@router.message(F.text == BTN_MARKET)
@router.message(Command("market"))
async def market(m: Message):
    n = (await db.fetchall("SELECT COUNT(*) n FROM listings"))[0]["n"]
    await m.answer(f"📈 <b>Аналитика рынка</b>\nВ базе {n} объявлений OLX и Otomoto.", reply_markup=MENU)


@router.callback_query(F.data == "an:menu")
async def market_menu(c: CallbackQuery):
    await c.message.edit_text("📈 <b>Аналитика рынка</b>", reply_markup=MENU)
    await c.answer()


BACK = [btn("⬅️ Рынок", "an:menu")]


# ---------- горячие модели ----------
@router.callback_query(F.data == "an:hot")
async def hot(c: CallbackQuery):
    groups = defaultdict(list)
    for r in await _rows():
        groups[(r["make"], r["model"])].append(r)
    res = []
    for (make, model), rows in groups.items():
        if len(rows) < 8:
            continue
        med = statistics.median(r["price"] for r in rows)
        # разброс цен внутри одного года выпуска (иначе старые и новые машины дают ложный разброс)
        spreads, by_year = [], defaultdict(list)
        for r in rows:
            by_year[r["year"]].append(r["price"])
        for ps in by_year.values():
            if len(ps) >= 4:
                ps.sort()
                spreads += [(ps[3 * len(ps) // 4] - ps[len(ps) // 4]) / statistics.median(ps)] * len(ps)
        gone = _gone(rows)
        turnover = len(gone) / len(rows)
        life = [(r["last_seen"] - (_ts(r["created_at"]) or r["first_seen"])) / DAY for r in gone]
        days = statistics.median(life) if life else None
        liq = clamp(turnover * 250) if gone else 30
        speed = clamp(100 - days * 2) if days is not None else 40
        # внутри года цены обычно гуляют на 20–60% (пробег, мотор): 20% → 20 баллов, 60% → 100
        spread = clamp((statistics.mean(spreads) - 0.1) * 200) if spreads else 40
        res.append({"k": (make, model), "n": len(rows), "med": med, "gone": len(gone), "days": days,
                    "liq": round(liq), "speed": round(speed), "spread": round(spread),
                    "total": round(0.4 * liq + 0.3 * speed + 0.3 * spread)})
    if not res:
        await c.message.edit_text("Пока мало данных: нужно хотя бы 8 объявлений одной модели. Запусти пару поисков."
                                  + NOTE, reply_markup=markup([BACK]))
        await c.answer()
        return
    res.sort(key=lambda x: -x["total"])
    lines = ["🔥 <b>Горячие модели</b> (60 дней)\n"]
    for i, x in enumerate(res[:10], 1):
        days = f"уходят за ~{x['days']:.0f} дн" if x["days"] is not None else "продаж пока не видно"
        lines.append(f"{emoji(x['total'])} <b>{i}. {html.escape(await _label(*x['k']))}</b> — {x['total']}/100")
        lines.append(f"   {x['n']} шт · медиана {money(x['med'])} · ушло {x['gone']} · {days}")
        lines.append(f"   💧Оборот {x['liq']} · ⚡Скорость {x['speed']} · 💰Разброс цен {x['spread']}")
    lines.append("\n💧 сколько объявлений исчезло (продано/снято) · ⚡ как быстро · 💰 разброс цен — шанс купить ниже рынка"
                 + NOTE)
    await c.message.edit_text("\n".join(lines), reply_markup=markup([BACK]))
    await c.answer()


# ---------- цены по модели ----------
@router.callback_query(F.data == "an:tr")
async def trend_pick(c: CallbackQuery):
    top = await db.fetchall("SELECT make, model, COUNT(*) n FROM listings WHERE make IS NOT NULL AND model IS NOT NULL "
                            "AND price>1000 GROUP BY make, model HAVING n>=5 ORDER BY n DESC LIMIT 16")
    if not top:
        await c.message.edit_text("Пока мало данных." + NOTE, reply_markup=markup([BACK]))
        await c.answer()
        return
    rows = [[btn(f"{await _label(t['make'], t['model'])} ({t['n']})", f"an:t:{t['make']}:{t['model']}")] for t in top]
    await c.message.edit_text("📉 Выбери модель:", reply_markup=markup(rows + [BACK]))
    await c.answer()


def bars(vals):
    lo, hi = min(vals), max(vals)
    return "".join(BARS[int((v - lo) / (hi - lo) * 7) if hi > lo else 3] for v in vals)


@router.callback_query(F.data.startswith("an:t:"))
async def trend(c: CallbackQuery):
    _, _, make, model = c.data.split(":", 3)
    rows = [r for r in await _rows(90) if r["make"] == make and r["model"] == model]
    if not rows:
        await c.answer("Нет данных", show_alert=True)
        return
    now = time.time()
    weeks = []
    for w in range(11, -1, -1):  # 12 недель: медиана цен объявлений, которые бот реально видел в ту неделю
        a, b = now - (w + 1) * 7 * DAY, now - w * 7 * DAY
        ps = [r["price"] for r in rows if r["first_seen"] < b and r["last_seen"] >= a]
        if len(ps) >= 3:
            weeks.append((datetime.fromtimestamp(b), statistics.median(ps), len(ps)))
    lines = [f"📉 <b>{html.escape(await _label(make, model))}</b> — {len(rows)} объявлений\n"]
    if len(weeks) >= 2:
        ch = (weeks[-1][1] - weeks[0][1]) / weeks[0][1] * 100
        lines.append(f"<b>По неделям</b>: {bars([w[1] for w in weeks])}  {ch:+.1f}% за {len(weeks)} нед.")
        lines += [f"   {d:%d.%m}: {money(p)} ({n} шт)" for d, p, n in weeks[-6:]]
    else:
        lines.append("По неделям — пока мало истории (нужно ≥2 недели).")
    by_year = defaultdict(list)
    for r in rows:
        if r["year"]:
            by_year[r["year"]].append(r)
    lines.append("\n<b>По годам</b> (медиана · пробег · шт)")
    prev = None
    for y in sorted(by_year):
        rs = by_year[y]
        if len(rs) < 2:
            continue
        p = statistics.median(r["price"] for r in rs)
        kms = [r["mileage"] for r in rs if r["mileage"]]
        step = f" · +{(p - prev) / prev * 100:.0f}% к пред." if prev and p > prev else ""
        lines.append(f"   {y}: <b>{money(p)}</b> · {int(statistics.median(kms) / 1000) if kms else '—'}k km · {len(rs)}{step}")
        prev = p
    gone = _gone(rows)
    if gone:
        life = [(r["last_seen"] - (_ts(r["created_at"]) or r["first_seen"])) / DAY for r in gone]
        lines.append(f"\n⏱ Ушло с рынка: {len(gone)} · висят в среднем {statistics.median(life):.0f} дн.")
    biz = sum(r["business"] for r in rows)
    lines.append(f"🏢 Фирм {biz * 100 // len(rows)}% · 👤 частников {100 - biz * 100 // len(rows)}%" + NOTE)
    await c.message.edit_text("\n".join(lines), reply_markup=markup([[btn("⬅️ Модели", "an:tr")], BACK]))
    await c.answer()


# ---------- рейтинг продавцов ----------
@router.callback_query(F.data == "an:dl")
async def dealers(c: CallbackQuery):
    rows = await _rows()
    # медиана по той же модели и году — база для сравнения
    base = defaultdict(list)
    for r in rows:
        base[(r["make"], r["model"], r["year"])].append(r["price"])
    sellers = defaultdict(lambda: {"name": "", "ratios": [], "n": 0, "src": ""})
    for r in rows:
        d = json.loads(r["data"])
        sid = d.get("seller_id")
        comps = base[(r["make"], r["model"], r["year"])]
        if not sid or not r["business"] or len(comps) < 3:
            continue
        s = sellers[sid]
        s["name"] = d.get("seller_name") or s["name"] or "без названия"
        s["src"] = r["uid"].split(":")[0].upper()
        s["n"] += 1
        s["ratios"].append(r["price"] / statistics.median(comps) - 1)
    rated = [(statistics.mean(s["ratios"]), s) for s in sellers.values() if len(s["ratios"]) >= 2]
    if len(rated) < 3:
        await c.message.edit_text("🏢 Пока мало данных о продавцах: имена собираются с версии 4.0. "
                                  "Через пару проверок поисков рейтинг появится." + NOTE, reply_markup=markup([BACK]))
        await c.answer()
        return
    rated.sort(key=lambda x: x[0])
    lines = ["🏢 <b>Рейтинг продавцов-фирм</b>\nСредняя цена их машин к рынку (та же модель и год)\n",
             "🟢 <b>Дешевле рынка — у них можно урвать</b>"]
    for r, s in rated[:7]:
        if r < 0:
            lines.append(f"   {r * 100:+.0f}% · {html.escape(s['name'][:40])} ({s['n']} шт, {s['src']})")
    lines.append("\n🔴 <b>Дороже рынка</b>")
    for r, s in rated[::-1][:5]:
        if r > 0:
            lines.append(f"   {r * 100:+.0f}% · {html.escape(s['name'][:40])} ({s['n']} шт, {s['src']})")
    await c.message.edit_text("\n".join(lines) + NOTE, reply_markup=markup([BACK]))
    await c.answer()
