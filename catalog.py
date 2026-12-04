"""Справочник марок/моделей/поколений с Otomoto (обновляется раз в 7 дней)."""
import json
import time

from config import CATALOG_PATH
from scrapers import otomoto

_cat = None


async def get():
    global _cat
    if _cat:
        return _cat
    if CATALOG_PATH.exists() and time.time() - CATALOG_PATH.stat().st_mtime < 7 * 86400:
        _cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        return _cat
    fresh = await otomoto.fetch_catalog()
    if fresh and fresh["makes"]:
        CATALOG_PATH.write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
        _cat = fresh
    elif CATALOG_PATH.exists():
        _cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return _cat


def _sorted(items):
    return sorted(items, key=lambda x: -x["count"])


async def makes():
    return _sorted((await get())["makes"])


async def models(make):
    return _sorted((await get())["models"].get(make, []))


async def gens(make, model):
    return (await get())["gens"].get(f"{make}|{model}", [])


async def name(kind, *ids):
    items = {"make": makes, "model": models, "gen": gens}[kind]
    lst = await (items(*ids[:-1]) if kind != "make" else items())
    return next((x["name"] for x in lst if x["id"] == ids[-1]), ids[-1])
