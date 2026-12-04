"""Необязательная ИИ-проверка (Claude). Тратит токены только на объявления, прошедшие фильтры."""
import json
import logging

import db
from config import AI_LIMIT, AI_MODEL, ANTHROPIC_API_KEY

log = logging.getLogger("ai")
_client = None

if ANTHROPIC_API_KEY:
    import anthropic

    _client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)

TRI = {"type": "string", "enum": ["yes", "no", "unknown"]}

LISTING_SCHEMA = {
    "type": "object",
    "properties": {
        "runs": TRI,
        "accident_free": TRI,
        "registered_pl": TRI,
        "right_hand_drive": TRI,
        "red_flags": {"type": "array", "items": {"type": "string"}},
        "quality_adj": {"type": "integer"},
        "summary": {"type": "string"},
    },
    "required": ["runs", "accident_free", "registered_pl", "right_hand_drive", "red_flags", "quality_adj", "summary"],
    "additionalProperties": False,
}

ENGINE_SCHEMA = {
    "type": "object",
    "properties": {
        "engines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"idx": {"type": "integer"}, "reliability": {"type": "integer"},
                               "note": {"type": "string"}},
                "required": ["idx", "reliability", "note"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["engines"],
    "additionalProperties": False,
}

LISTING_SYSTEM = (
    "Ты помогаешь перекупщику авто в Польше. Прочитай объявление (обычно на польском) и верни JSON. "
    "runs: машина на ходу? accident_free: бездтп (bezwypadkowy)? registered_pl: зарегистрирована в Польше / "
    "польские номера / opłacony? right_hand_drive: руль справа или англик? Ставь unknown, если в тексте нет данных. "
    "red_flags: до 4 коротких скрытых проблем на русском (стуки, коррозия, ошибки, перекрут и т.п.). "
    "quality_adj: поправка качества от -20 до +20. summary: одна фраза на русском до 120 символов."
)


async def available():
    return bool(_client) and bool(await db.get_setting("ai_on", 1)) and int(await db.get_setting("ai_used", 0)) < AI_LIMIT


async def _ask(system, user, schema, max_tokens):
    resp = await _client.beta.messages.create(
        model=AI_MODEL,
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=system,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": user}],
    )
    if resp.stop_reason == "refusal":
        return None
    text = next((b.text for b in resp.content if b.type == "text"), None)
    return json.loads(text) if text else None


async def analyze_listing(l):
    if not await available():
        return None
    params = (f"{l.get('title')} | {l.get('year')} | {l.get('mileage')} km | {l.get('fuel')} | "
              f"{l.get('capacity')} cm3 | {l.get('power')} KM | {l.get('price')} PLN | "
              f"pochodzenie: {l.get('country_origin')} | firma: {bool(l.get('business'))}")
    # описание обрезаем до 2500 символов — экономия токенов, суть обычно в начале
    user = f"{params}\n\nOPIS:\n{(l.get('description') or '')[:2500]}"
    try:
        res = await _ask(LISTING_SYSTEM, user, LISTING_SCHEMA, 2048)
    except Exception as e:
        log.warning("AI error: %s", e)
        return None
    await db.incr_setting("ai_used")
    if res:
        res["quality_adj"] = max(-20, min(20, int(res.get("quality_adj", 0))))
    return res


async def rate_engines(make, model, gen_name, variants):
    """Надёжность моторов модели (1 запрос на модель, кэшируется на 30 дней)."""
    if not _client or not await db.get_setting("ai_on", 1):
        return None
    key = f"engines:{make}:{model}:{gen_name}:" + ",".join(v["label"] for v in variants)
    cached = await db.cache_get(key, 30 * 86400)
    if cached:
        return cached
    lines = "\n".join(f"{i}. {v['label']}" for i, v in enumerate(variants))
    user = (f"Авто: {make} {model} {gen_name or ''}. Оцени надёжность и репутацию каждого мотора на вторичном "
            f"рынке Польши (1-100) и дай заметку до 60 символов на русском (типичные болячки).\n{lines}")
    try:
        res = await _ask("Ты эксперт по подержанным авто в Европе. Отвечай JSON.", user, ENGINE_SCHEMA, 3000)
    except Exception as e:
        log.warning("AI error: %s", e)
        return None
    if res:
        out = {e["idx"]: {"rel": max(1, min(100, e["reliability"])), "note": e["note"]} for e in res["engines"]}
        await db.cache_set(key, out)
        return {str(k): v for k, v in out.items()}
    return None
