"""Анализ рынка модели и проверка поисков."""
import asyncio
import html
import logging
import re
import statistics
from collections import Counter, defaultdict

from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

import ai
import db
import details
import filters
import scoring
from config import MAX_SEND_PER_RUN, OLX_PAGES, OTOMOTO_PAGES
import learner as learners
from learner import features
from scoring import emoji, money
from scrapers import olx, otomoto

log = logging.getLogger("monitor")
run_lock = asyncio.Lock()

FUEL_RU = {"petrol": "бензин", "diesel": "дизель", "lpg": "бензин+LPG", "hybrid": "гибрид", "electric": "электро"}
GEAR_RU = {"manual": "механика", "automatic": "автомат"}
VER_RE = re.compile(r"\b(\d\.\d)\s*([A-Za-z][A-Za-z\-]{1,7})?")


def _med(xs):
    xs = [x for x in xs if x]
    return statistics.median(xs) if xs else None


# ---------- мгновенная оценка модели и её моторов ----------
async def analyze_market(p):
    oto, total = await otomoto.search(p, pages=3, strict=True, business=False, order="relevance_web")
    olx_l = await olx.search(p, pages=1)
    for l in oto + olx_l:
        await db.upsert_listing(l)
    await db.commit()
    groups = defaultdict(list)
    for l in oto + olx_l:
        if not (l.get("capacity") and l.get("fuel")) and l.get("fuel") != "electric":
            continue
        cap = round((l.get("capacity") or 0) / 100) * 100
        groups[(l["fuel"], cap, l.get("power") or 0)].append(l)
    sample = len(oto + olx_l) or 1
    variants = []
    for (fuel, cap, power), ls in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:8]:
        codes = Counter()
        for l in ls:
            m = VER_RE.search(l.get("version") or l.get("title") or "")
            if m and m.group(2):
                codes[f"{m.group(1)} {m.group(2).upper()}"] += 1
        name = codes.most_common(1)[0][0] if codes else (f"{cap / 1000:.1f}" if cap else "")
        label = f"{name} {power}KM {FUEL_RU.get(fuel, fuel)}".strip()
        prices = sorted(l["price"] for l in ls)
        median = statistics.median(prices)
        q1, q3 = prices[len(prices) // 4], prices[(3 * len(prices)) // 4]
        spread = scoring.clamp(30 + ((q3 - q1) / median - 0.1) * 230) if len(prices) >= 4 else 50
        liq, _ = scoring.liquidity(total * len(ls) / sample, [scoring.age_days(l["created_at"]) for l in ls])
        yrs, kms = _med([l["year"] for l in ls]), _med([l["mileage"] for l in ls])
        if yrs and kms:
            per_year = kms / max(1, 2026.5 - yrs)
            qual = 80 if per_year < 15000 else 65 if per_year < 20000 else 50 if per_year < 25000 else 35
        else:
            qual = 55
        variants.append({"label": label, "fuel": fuel, "cap": cap, "power": power, "count": len(ls),
                         "median": median, "year": yrs, "km": kms, "liq": liq, "spread": round(spread),
                         "qual": qual, "note": ""})
    rel = await ai.rate_engines(p.get("make_name"), p.get("model_name"), p.get("gen_name"), variants) if variants else None
    for i, v in enumerate(variants):
        r = (rel or {}).get(str(i))
        if r:
            v["qual"] = round(0.4 * v["qual"] + 0.6 * r["rel"])
            v["note"] = r["note"]
        v["total"] = round(0.35 * v["liq"] + 0.30 * v["spread"] + 0.35 * v["qual"])
    all_liq, _ = scoring.liquidity(total, [scoring.age_days(l["created_at"]) for l in oto])
    return {"total": total, "liq": all_liq, "median": _med([l["price"] for l in oto + olx_l]), "variants": variants}


def market_text(title, m):
    lines = [f"📈 <b>{html.escape(title)}</b>",
             f"На Otomoto (зарег. PL, без ДТП): <b>{m['total']}</b> шт · медиана {money(m['median'])} · "
             f"ликвидность {emoji(m['liq'])}{m['liq']}", ""]
    if not m["variants"]:
        lines.append("Не нашёл моторов — мало объявлений.")
    for i, v in enumerate(m["variants"], 1):
        lines.append(f"{emoji(v['total'])} <b>{i}. {html.escape(v['label'])}</b> — <b>{v['total']}/100</b>")
        lines.append(f"   💧Ликв {v['liq']} · 💰Маржа {v['spread']} · ⭐Кач {v['qual']}")
        km = f"{int(v['km'] / 1000)}k km" if v["km"] else "—"
        lines.append(f"   {v['count']} шт · {money(v['median'])} · {int(v['year'] or 0)} г · {km}")
        if v["note"]:
            lines.append(f"   🔧 {html.escape(v['note'])}")
    lines.append("\n💧 ликвидность — спрос/оборот · 💰 маржа — разброс цен (шанс купить ниже рынка) · ⭐ качество мотора")
    return "\n".join(lines)


# ---------- проверка поиска ----------
async def run_search(bot: Bot, chat_id: int, s: dict, preview=False) -> dict:
    """preview=True — разовый поиск (голосом/текстом): смотрим все объявления и шлём топ-5 без порога.
    chat_id — это и есть человек: у каждого свои «уже видел», настройки и модель вкуса."""
    p = s["params"]
    user = chat_id
    learner = await learners.get(user)
    st = {"found": 0, "new": 0, "passed": 0, "sent": 0, "rejected": Counter()}
    olx_l = await olx.search(p, pages=OLX_PAGES)  # приоритет — OLX
    oto, total = await otomoto.search(p, pages=OTOMOTO_PAGES, strict=True, business=False)
    all_l = list({l["uid"]: l for l in olx_l + oto}.values())
    st["found"] = len(all_l)
    fresh = []
    for l in all_l:
        await db.upsert_listing(l, s["id"])
        old = await db.user_state(user, l["uid"])
        if preview:
            if not (old and old["sent"]):
                fresh.append(l)
            continue
        # фильтр этого поиска уже отсеял и цена не упала на 3%+ — не смотрим
        rej = await db.rejected_price(s["id"], l["uid"])
        if rej is not None and l["price"] >= rej * 0.97:
            continue
        # новое, ещё не проверенное или подешевело на 3%+ с прошлой проверки
        if old is None or old["checked_price"] is None or \
                (not old["sent"] and l["price"] < old["checked_price"] * 0.97):
            fresh.append(l)
    await db.commit()
    st["new"] = len(fresh)
    liq, _ = scoring.liquidity(total, [scoring.age_days(l["created_at"]) for l in oto])
    threshold = 0 if preview else int(await db.get_user_setting(user, "threshold"))
    limit = 5 if preview else MAX_SEND_PER_RUN
    d1, d2 = int(await db.get_user_setting(user, "disc_min")), int(await db.get_user_setting(user, "disc_max"))

    cands = []
    for l in fresh:
        ok, why, flags, dq = filters.check(l, p)
        if ok and not filters.engine_ok(l, p):
            ok, why = False, "другой мотор"
        if not ok:
            st["rejected"][why] += 1
            if not preview:  # отказ фильтра — только для этого поиска, другим поискам он не мешает
                await db.mark_rejected(s["id"], l["uid"], l["price"])
            continue
        price_s, median, n = await scoring.price_vs_market(l)
        cands.append({"l": l, "price_s": price_s, "median": median, "n": n, "flags": flags, "dq": dq,
                      "ai_adj": 0, "note": None, "base": scoring.total(price_s, liq, scoring.quality(l, dq))})
    await db.commit()
    cands.sort(key=lambda c: -c["base"])

    sent_uids = []
    for i, c in enumerate(cands):
        if st["sent"] >= limit:
            break
        if c["base"] < threshold - 15:
            # дальше только хуже — не тратим запросы, но помечаем проверенными (иначе каждый раз «новые»;
            # если подешевеют на 3%+, бот посмотрит их снова)
            for rest in cands[i:]:
                await db.mark_checked(user, rest["l"]["uid"], rest["l"]["price"], rest["base"], {})
            break
        l = c["l"]
        # полная карточка: все фото, полное описание (у Otomoto в выдаче только кусок)
        det = await details.fetch(l)
        if det["description"] and len(det["description"]) > len(l.get("description") or ""):
            l = dict(l, description=det["description"])
            ok, why, flags, dq = filters.check(l, p)
            if not ok:
                st["rejected"][why] += 1
                if not preview:
                    await db.mark_rejected(s["id"], l["uid"], l["price"])
                continue
            c.update(l=l, flags=flags, dq=dq)
        # ИИ — только для тех, кто реально претендует на отправку
        if c["base"] >= threshold - 10:
            res = await ai.analyze_listing(l)
            if res:
                bad = [ru for k, ru in (("runs", "не на ходу"), ("accident_free", "после ДТП"),
                                        ("registered_pl", "не зарег. PL")) if res[k] == "no"]
                if res["right_hand_drive"] == "yes":
                    bad.append("англик")
                if bad:
                    st["rejected"]["ИИ: " + bad[0]] += 1
                    await db.mark_checked(user, l["uid"], l["price"], 0, {})
                    continue
                c["ai_adj"], c["note"] = res["quality_adj"], res["summary"]
                c["flags"] = c["flags"] + [f"🚩 {html.escape(x)}" for x in res["red_flags"][:3]]
        qual_s = round(scoring.clamp(scoring.quality(l, c["dq"]) + c["ai_adj"]))
        base = scoring.total(c["price_s"], liq, qual_s)
        feats = features(l, c["price_s"], liq, qual_s)
        prob = learner.predict(feats) if learner.trained else None
        final = round(0.7 * base + 0.3 * prob * 100) if prob is not None else base
        await db.mark_checked(user, l["uid"], l["price"], final, feats)
        review = not preview and prob is not None and prob >= 0.6 and final < threshold and final >= 35
        if not (final >= threshold or review) or await db.is_duplicate_sent(user, l):
            continue
        await db.cache_set(f"flags:{l['uid']}", c["flags"])
        try:
            await send_offer(bot, chat_id, s, final, l, c["price_s"], liq, qual_s, c["median"], c["n"], c["flags"],
                             c["note"], review, det, d1=d1, d2=d2)
            await db.mark_sent(user, l["uid"])
            sent_uids.append(l["uid"])
            st["sent"] += 1
            await asyncio.sleep(0.5)
        except Exception as e:
            log.exception("send failed: %s", e)
            await db.mark_checked(user, l["uid"], None, final, feats)  # не дошло — попробуем в следующий раз
    await db.commit()
    st["passed"] = len(cands)
    if not preview:
        await db.touch_search(s["id"])
    return st


async def send_offer(bot, chat_id, s, final, l, price_s, liq, qual_s, median, n, flags, note, review, det, d1, d2):
    lo, hi, m1, m2 = scoring.bargain(l["price"], median, d1, d2)
    head = "🔍 <b>На проверку</b> (похоже на твой вкус)\n" if review else ""
    diff = f" ({(l['price'] - median) / median * 100:+.0f}%)" if median else ""
    market = f"рынок ≈ {money(median)} (аналогов {n}){diff}" if median else "рынок: мало данных"
    km = f"{l['mileage']:,} km".replace(",", " ") if l.get("mileage") else "— km"
    eng = " · ".join(x for x in (f"{l['capacity'] / 1000:.1f}" if l.get("capacity") else None,
                                 FUEL_RU.get(l.get("fuel"), l.get("fuel")), GEAR_RU.get(l.get("gearbox"), l.get("gearbox")),
                                 f"{l['power']} KM" if l.get("power") else None) if x)
    seller = "🏢 Фирма" if l.get("business") else "👤 Частник"
    _, key_opts = details.equipment_text(det)
    equip = f" · 🧰 опций ⭐{key_opts}" if det["equipment"] else ""
    lines = [
        f"{head}{emoji(final)} <b>{final}/100</b> · {html.escape(l['title'][:70])}",
        f"📅 {l.get('year') or '—'} · 🛣 {km} · {html.escape(eng)}",
        f"💰 <b>{money(l['price'])}</b> · {market}",
        f"🤝 Предложить: <b>{money(lo)} – {money(hi)}</b> (−{d2}…−{d1}%)",
        f"📦 Маржа при перепродаже по рынку: ≈ {money(m1)} – {money(m2)}",
        f"📊 Цена {emoji(price_s)}{price_s} · Ликвидн. {emoji(liq)}{liq} · Качество {emoji(qual_s)}{qual_s}{equip}",
        f"{seller} · {html.escape(l.get('city') or '')} · {l['source'].upper()} · 🔎 {html.escape(s['name'])}",
    ]
    other = [f for f in flags if not f.startswith("🩺")]
    if other:
        lines.append(" · ".join(other))
    lines += [f for f in flags if f.startswith("🩺")]  # проблемы машины — отдельной строкой
    if note:
        lines.append(f"🤖 {html.escape(note)}")
    text = "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👍 Интересно", callback_data=f"fb:1:{l['uid']}"),
         InlineKeyboardButton(text="👎 Мимо", callback_data=f"fb:0:{l['uid']}")],
        [InlineKeyboardButton(text="⭐ В гараж", callback_data=f"gr:add:{l['uid']}"),
         InlineKeyboardButton(text="📋 Комплектация и вопросы", callback_data=f"eq:{l['uid']}")],
        [InlineKeyboardButton(text="🔗 Открыть объявление", url=l["url"])],
    ])
    photo = await details.pick_photo(l, det) if len(text) <= 1024 else None
    if photo:
        try:
            await bot.send_photo(chat_id, BufferedInputFile(photo, f"{l['uid'].replace(':', '_')}.jpg"),
                                 caption=text, reply_markup=kb)
            return
        except Exception as e:
            log.warning("photo failed: %s", e)
    await bot.send_message(chat_id, text, reply_markup=kb, disable_web_page_preview=True)


def stats_text(name, st):
    rej = ", ".join(f"{k}: {v}" for k, v in st["rejected"].most_common(5)) or "—"
    return (f"✅ <b>{html.escape(name)}</b>: найдено {st['found']}, новых {st['new']}, "
            f"прошли фильтры {st['passed']}, отправлено {st['sent']}\n   отсеяно: {html.escape(rej)}")
