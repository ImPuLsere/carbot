import asyncio
import logging
import random
import time
from urllib.parse import urlsplit

from curl_cffi.requests import AsyncSession

log = logging.getLogger("http")
_session: AsyncSession | None = None
_lock = asyncio.Lock()
# «предохранитель»: сайт не отвечает 2 раза подряд — 5 минут его не трогаем, чтобы не висеть по 20 с на каждом запросе
_fails: dict[str, int] = {}
_down_until: dict[str, float] = {}
DOWN_FOR = 300


def _host(url):
    return urlsplit(url).hostname or ""


def is_down(url):
    return _down_until.get(_host(url), 0) > time.time()


def _net_fail(url):
    h = _host(url)
    _fails[h] = _fails.get(h, 0) + 1
    if _fails[h] >= 2:
        if not is_down(url):
            log.warning("%s не отвечает — пропускаю его %d мин", h, DOWN_FOR // 60)
        _down_until[h] = time.time() + DOWN_FOR
        _fails[h] = 0


def _net_ok(url):
    h = _host(url)
    _fails.pop(h, None)
    _down_until.pop(h, None)


def session() -> AsyncSession:
    global _session
    if _session is None:
        _session = AsyncSession(impersonate="chrome", timeout=30,
                                headers={"Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8"})
    return _session


async def get_bytes(url):
    """Картинка (без общей очереди — CDN не банит)."""
    if is_down(url):
        return None
    try:
        r = await session().get(url)
        _net_ok(url)
        return r.content if r.status_code == 200 else None
    except Exception as e:
        log.warning("IMG %s failed: %s", url, e)
        _net_fail(url)
        return None


async def get(url, params=None, as_json=False, retries=3):
    """GET с паузами между запросами, чтобы сайты не банили."""
    for attempt in range(retries):
        if is_down(url):
            return None
        async with _lock:
            await asyncio.sleep(random.uniform(1.2, 2.8))
            try:
                r = await session().get(url, params=params)
                _net_ok(url)
            except Exception as e:  # сеть / таймаут
                log.warning("GET %s failed: %s", url, e)
                _net_fail(url)
                r = None
        if r is not None and r.status_code == 200:
            return r.json() if as_json else r.text
        code = r.status_code if r is not None else "ERR"
        log.warning("GET %s -> %s (попытка %d)", url, code, attempt + 1)
        await asyncio.sleep(5 * (attempt + 1))
    return None
