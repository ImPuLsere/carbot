"""Оценки 1–100: цена (против рынка), ликвидность, качество + итог и торг."""
import math
import statistics
from datetime import datetime, timezone

import db


def clamp(x, lo=1, hi=100):
    return max(lo, min(hi, x))


def emoji(score):
    if score >= 75:
        return "🟢"
    if score >= 50:
        return "🟡"
    if score >= 35:
        return "🟠"
    return "🔴"


def money(x):
    return f"{int(round(x)):,}".replace(",", " ") + " zł" if x else "—"


def age_days(iso):
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)
    except (AttributeError, ValueError):
        return None


# ---------- ликвидность ----------
def liquidity(total_count, ages):
    """Чем больше машин на рынке и чем меньше они висят — тем ликвиднее."""
    supply = clamp(100 * math.log10((total_count or 0) + 1) / math.log10(800), 0, 100)
    ages = [a for a in ages if a is not None]
    if ages:
        med_age = statistics.median(ages)
        turnover = clamp(100 * (1 - med_age / 60), 0, 100)
    else:
        turnover = 50
    return round(clamp(0.6 * supply + 0.4 * turnover)), total_count


# ---------- цена против рынка ----------
async def price_vs_market(l):
    """(оценка_цены, медиана, кол-во аналогов)."""
    if not (l.get("make") and l.get("model") and l.get("year")):
        return 50, None, 0
    rows = []
    for span in (1, 2):
        rows = await db.comps(l["make"], l["model"], l.get("fuel"), l["year"], l["uid"], year_span=span)
        # тот же мотор, если известен
        if l.get("capacity"):
            same = [r for r in rows if r["capacity"] and abs(r["capacity"] - l["capacity"]) <= 100]
            if len(same) >= 5:
                rows = same
        if len(rows) >= 5:
            break
    if len(rows) < 4:
        ev = {"BELOW": 75, "IN": 50, "ABOVE": 25}.get(l.get("price_eval"), 50)
        return ev, None, len(rows)
    # поправка на пробег: ±1.5% цены за каждые 10 тыс. км разницы от аналога
    adj = []
    for r in rows:
        price = r["price"]
        if l.get("mileage") and r.get("mileage"):
            price *= 1 + 0.015 * (r["mileage"] - l["mileage"]) / 10000
        adj.append(price)
    median = statistics.median(adj)
    discount = (median - l["price"]) / median          # +0.15 = на 15% дешевле рынка
    score = clamp(50 + discount * 250)
    return round(score), median, len(rows)


# ---------- качество ----------
def quality(l, text_delta):
    q = 65.0
    if l.get("year") and l.get("mileage"):
        years = max(1, datetime.now().year - l["year"] + 0.5)
        per_year = l["mileage"] / years
        q += 15 if per_year < 12000 else 6 if per_year < 18000 else -4 if per_year < 25000 else -14
    if l.get("mileage") and l["mileage"] > 300000:
        q -= 10
    if l.get("photos") is not None:
        q += -6 if l["photos"] < 5 else 3 if l["photos"] >= 12 else 0
    if l["source"] == "olx" and len(l.get("description") or "") < 150:
        q -= 5
    if l.get("vin"):
        q += 3
    q += text_delta
    return round(clamp(q))


def total(price_s, liq_s, qual_s):
    return round(clamp(0.45 * price_s + 0.25 * liq_s + 0.30 * qual_s))


def bargain(price, median, disc_min, disc_max):
    """Цена, которую предлагаем продавцу, и маржа до рыночной цены."""
    hi = price * (1 - disc_min / 100)
    lo = price * (1 - disc_max / 100)
    resale = median or price
    return lo, hi, resale - hi, resale - lo
