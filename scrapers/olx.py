import re
from html import unescape

import http_client

API = "https://www.olx.pl/api/v1/offers/"
CATEGORY_CARS = 84
TAG_RE = re.compile(r"<[^>]+>")
# OLX иногда отдаёт модели BMW из венгерского каталога: «5-os-sorozat» = «seria-5»
HU_SERIES_RE = re.compile(r"^(\d)-[a-z]{1,3}-sorozat$")


def norm_model(key):
    m = HU_SERIES_RE.match(key or "")
    return f"seria-{m.group(1)}" if m else key

MAKE_ALIASES = {"volkswagen": ["vw"], "mercedes-benz": ["mercedes", "mb"], "alfa-romeo": ["alfa"],
                "land-rover": ["land rover", "range rover"], "mini": ["mini"], "skoda": ["škoda"],
                "citroen": ["citroën"], "bmw": ["bmw"]}


def _int(x):
    try:
        return int(float(str(x).replace(" ", "")))
    except (TypeError, ValueError):
        return None


def normalize(o):
    prm = {}
    for p in o.get("params", []):
        v = p.get("value") or {}
        prm[p["key"]] = v
    price = prm.get("price", {})
    photos = o.get("photos") or []
    photo = photos[0]["link"].replace("{width}x{height}", "640x480") if photos else None
    rhd_label = (prm.get("righthanddrive") or {}).get("label", "").lower()
    cond = (prm.get("condition") or {}).get("key")
    loc = o.get("location") or {}
    return {
        "uid": f"olx:{o['id']}",
        "source": "olx",
        "url": o.get("url"),
        "title": o.get("title") or "",
        "make": None,  # подставляется из параметров поиска после проверки
        "model": norm_model((prm.get("model") or {}).get("key")),
        "version": None,
        "year": _int((prm.get("year") or {}).get("key")),
        "mileage": _int((prm.get("milage") or {}).get("key")),
        "fuel": (prm.get("petrol") or {}).get("key"),
        "capacity": _int((prm.get("enginesize") or {}).get("key")),
        "power": _int((prm.get("enginepower") or {}).get("key")),
        "gearbox": (prm.get("transmission") or {}).get("key"),
        "price": _int(price.get("value")),
        "currency": price.get("currency", "PLN"),
        "business": 1 if o.get("business") else 0,
        "seller_id": f"olx:{(o.get('user') or {}).get('id')}" if (o.get("user") or {}).get("id") else None,
        "seller_name": ((o.get("user") or {}).get("company_name") or (o.get("user") or {}).get("name") or "").strip(),
        "city": ((loc.get("city") or {}).get("name") or ""),
        "region": ((loc.get("region") or {}).get("name") or ""),
        "created_at": o.get("created_time"),
        "description": unescape(TAG_RE.sub(" ", o.get("description") or "")),
        "photo": photo,
        "photo_list": [p["link"].replace("{width}x{height}", "800x600") for p in photos[:6]],
        "photos": len(photos),
        "country_origin": (prm.get("country_origin") or {}).get("key"),
        "vin": bool((prm.get("vin") or {}).get("key")),
        "price_eval": None,
        "cepik": False,
        "damaged": cond == "damaged",
        "no_accident": None,      # OLX не даёт поля — проверяем по тексту
        "registered_pl": None,    # тоже по тексту
        "rhd": "prawej" in rhd_label,
    }


def _make_ok(l, p):
    make = p.get("make")
    if not make:
        return True
    names = {make.replace("-", " "), make, (p.get("make_name") or "").lower()} | set(MAKE_ALIASES.get(make, []))
    hay = (l["title"] + " " + (l["url"] or "")).lower()
    return any(n and n in hay for n in names)


def _gen_years(p):
    m = re.search(r"\((\d{4})-(\d{4})?\)", p.get("gen_name") or "")
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2)) if m.group(2) else None


async def search(p, pages=2, business=False):
    q = {"category_id": CATEGORY_CARS, "limit": 40, "sort_by": "created_at:desc",
         "filter_enum_condition[0]": "notdamaged"}
    text = " ".join(x for x in (p.get("make_name"), p.get("model_name")) if x)
    if text:
        q["query"] = text
    if business:
        q["owner_type"] = "business"
    if p.get("fuel"):
        q["filter_enum_petrol[0]"] = p["fuel"]
    if p.get("gearbox"):
        q["filter_enum_transmission[0]"] = p["gearbox"]
    y_from, y_to = p.get("year_from"), p.get("year_to")
    if p.get("generation") and not (y_from or y_to):
        y_from, y_to = _gen_years(p)
    for key, f, val in (("y1", "filter_float_year:from", y_from), ("y2", "filter_float_year:to", y_to),
                        ("p1", "filter_float_price:from", p.get("price_from")),
                        ("p2", "filter_float_price:to", p.get("price_to")),
                        ("m2", "filter_float_milage:to", p.get("mileage_to"))):
        if val:
            q[f] = val
    out = []
    for page in range(pages):
        qq = dict(q, offset=page * 40)
        d = await http_client.get(API, params=qq, as_json=True)
        if not d or not d.get("data"):
            break
        out += [normalize(o) for o in d["data"]]
        if len(d["data"]) < 40:
            break
    res = []
    for l in out:
        if not l["price"] or l["currency"] != "PLN":
            continue
        if p.get("model") and l["model"] != p["model"] and not (l["model"] or "").startswith(p["model"] + "-"):
            continue
        if not _make_ok(l, p):
            continue
        # OLX иногда игнорирует фильтры — перепроверяем сами
        if y_from and (l["year"] or 0) < y_from or y_to and (l["year"] or 9999) > y_to:
            continue
        if p.get("price_to") and l["price"] > p["price_to"] or p.get("price_from") and l["price"] < p["price_from"]:
            continue
        if p.get("mileage_to") and (l["mileage"] or 0) > p["mileage_to"]:
            continue
        if p.get("fuel") and l["fuel"] != p["fuel"]:
            continue
        if p.get("gearbox") and l["gearbox"] and l["gearbox"] != p["gearbox"]:
            continue
        l["make"] = p.get("make")
        res.append(l)
    return res
