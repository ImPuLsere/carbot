import json
import re

import http_client

NEXT_RE = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
BASE = "https://www.otomoto.pl/osobowe"

FUEL_TO_OTO = {"petrol": "petrol", "diesel": "diesel", "lpg": "petrol-lpg", "hybrid": "hybrid", "electric": "electric"}
OTO_TO_FUEL = {"petrol": "petrol", "diesel": "diesel", "petrol-lpg": "lpg", "petrol-cng": "lpg", "hybrid": "hybrid",
               "plugin-hybrid": "hybrid", "electric": "electric", "hydrogen": "other", "etanol": "other"}


def _url(p, strict=True, business=False, order="created_at_first:desc"):
    path = BASE
    if p.get("make"):
        path += "/" + p["make"]
        if p.get("model"):
            path += "/" + p["model"]
    q = {"search[order]": order}
    if strict:
        q.update({"search[filter_enum_damaged]": "0", "search[filter_enum_no_accident]": "1",
                  "search[filter_enum_registered]": "1"})
    if business:
        q["search[private_business]"] = "business"
    if p.get("generation"):
        q["search[filter_enum_generation]"] = p["generation"]
    if p.get("fuel"):
        q["search[filter_enum_fuel_type]"] = FUEL_TO_OTO.get(p["fuel"], p["fuel"])
    if p.get("gearbox"):
        q["search[filter_enum_gearbox]"] = p["gearbox"]
    for key, f in (("year_from", "filter_float_year:from"), ("year_to", "filter_float_year:to"),
                   ("price_from", "filter_float_price:from"), ("price_to", "filter_float_price:to"),
                   ("mileage_to", "filter_float_mileage:to"), ("cap_from", "filter_float_engine_capacity:from"),
                   ("cap_to", "filter_float_engine_capacity:to")):
        if p.get(key):
            q[f"search[{f}]"] = str(p[key])
    return path, q


def _advert_search(html):
    m = NEXT_RE.search(html or "")
    if not m:
        return None
    st = json.loads(m.group(1))["props"]["pageProps"].get("urqlState") or {}
    for v in st.values():
        try:
            data = json.loads(v["data"])
        except (TypeError, ValueError, KeyError):
            continue
        if isinstance(data, dict) and "advertSearch" in data:
            return data["advertSearch"]
    return None


def _int(x):
    try:
        return int(float(str(x).replace(" ", "")))
    except (TypeError, ValueError):
        return None


def normalize(n):
    prm = {p["key"]: p.get("value") for p in n.get("parameters", [])}
    disp = {p["key"]: p.get("displayValue") for p in n.get("parameters", [])}
    price = (n.get("price") or {}).get("amount") or {}
    thumb = (n.get("thumbnail") or {}).get("x2") or (n.get("thumbnail") or {}).get("x1")
    loc = n.get("location") or {}
    return {
        "uid": f"otomoto:{n['id']}",
        "source": "otomoto",
        "url": n.get("url"),
        "title": n.get("title") or "",
        "make": prm.get("make"),
        "model": prm.get("model"),
        "version": disp.get("version"),
        "year": _int(prm.get("year")),
        "mileage": _int(prm.get("mileage")),
        "fuel": OTO_TO_FUEL.get(prm.get("fuel_type"), prm.get("fuel_type")),
        "capacity": _int(prm.get("engine_capacity")),
        "power": _int(prm.get("engine_power")),
        "gearbox": prm.get("gearbox"),
        "price": _int(price.get("units") or price.get("value")),
        "currency": price.get("currencyCode", "PLN"),
        "business": 1 if (n.get("seller") or {}).get("__typename") == "ProfessionalSeller" else 0,
        "seller_id": f"oto:{n['sellerUUID']}" if n.get("sellerUUID") else None,
        "seller_name": ((n.get("sellerLink") or {}).get("name") or "").strip(),
        "city": ((loc.get("city") or {}).get("name") or ""),
        "region": ((loc.get("region") or {}).get("name") or ""),
        "created_at": n.get("createdAt"),
        "description": n.get("shortDescription") or "",
        "photo": thumb,
        "photos": None,
        "country_origin": prm.get("country_origin"),
        "price_eval": (n.get("priceEvaluation") or {}).get("indicator"),
        "cepik": bool(n.get("cepikVerified")),
        # Otomoto уже отфильтровал по этим полям
        "damaged": False, "no_accident": True, "registered_pl": True, "rhd": False,
    }


async def search(p, pages=2, strict=True, business=False, order="created_at_first:desc"):
    """Возвращает (объявления, totalCount)."""
    path, q = _url(p, strict=strict, business=business, order=order)
    out, total = [], 0
    for page in range(1, pages + 1):
        qq = dict(q)
        if page > 1:
            qq["page"] = str(page)
        html = await http_client.get(path, params=qq)
        a = _advert_search(html)
        if not a:
            break
        total = a.get("totalCount") or total
        edges = a.get("edges") or []
        out += [normalize(e["node"]) for e in edges if e.get("node")]
        if len(edges) < 32:
            break
    return [l for l in out if l["price"] and l["currency"] == "PLN"], total


# ---------- справочник марок / моделей / поколений ----------
def _find_states(o):
    if isinstance(o, dict):
        if isinstance(o.get("states"), list) and o["states"] and "filterId" in o["states"][0]:
            return o["states"]
        for v in o.values():
            r = _find_states(v)
            if r:
                return r
    elif isinstance(o, list):
        for v in o:
            r = _find_states(v)
            if r:
                return r
    return None


async def fetch_catalog():
    html = await http_client.get(BASE)
    m = NEXT_RE.search(html or "")
    if not m:
        return None
    st = json.loads(m.group(1))["props"]["pageProps"].get("urqlState") or {}
    states = None
    for v in st.values():
        try:
            states = _find_states(json.loads(v["data"]))
        except (TypeError, ValueError, KeyError):
            continue
        if states:
            break
    if not states:
        return None
    cat = {"makes": [], "models": {}, "gens": {}}

    def vals(s):
        return [{"id": x["id"], "name": x["name"], "count": x.get("counter") or 0}
                for g in s.get("values", []) for x in g.get("values", []) if x.get("id") != "other"]

    for s in states:
        cond = {c["filterId"]: c["value"] for c in s.get("conditions") or []}
        if s["filterId"] == "filter_enum_make" and not cond:
            cat["makes"] = vals(s)
        elif s["filterId"] == "filter_enum_model" and "filter_enum_make" in cond:
            cat["models"][cond["filter_enum_make"]] = vals(s)
        elif s["filterId"] == "filter_enum_generation" and "filter_enum_model" in cond:
            cat["gens"][f"{cond['filter_enum_make']}|{cond['filter_enum_model']}"] = vals(s)
    return cat
