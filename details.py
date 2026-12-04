"""Карточка объявления: все фото, полное описание, комплектация и вопросы продавцу."""
import json
import re
from html import unescape

import db
import http_client
from scrapers.otomoto import NEXT_RE

TAG_RE = re.compile(r"<[^>]+>")

GROUP_RU = {
    "audio_and_computing": "🎵 Мультимедиа", "comfort_and_addons": "🛋 Комфорт",
    "driver_assistance_systems": "🛡 Ассистенты", "safety": "🦺 Безопасность",
    "performance": "🏎 Ходовая/двигатель", "other": "📦 Другое",
}

GROUP_RU_PL = {"Audio i multimedia": "🎵 Мультимедиа", "Komfort i dodatki": "🛋 Комфорт",
               "Systemy wspomagania kierowcy": "🛡 Ассистенты", "Bezpieczeństwo": "🦺 Безопасность",
               "Osiągi i tuning": "🏎 Диски/ходовая", "Inne": "📦 Другое"}

# ключ Otomoto -> по-русски; * = опция, которая реально помогает продать машину
EQUIP_RU = {
    "apple_carplay": "*Apple CarPlay", "android_auto": "*Android Auto", "navigation_system": "*Навигация",
    "rear_view_camera": "*Камера заднего вида", "360_view_camera": "*Камера 360°",
    "park_distance_control_rear": "Парктроник задний", "park_distance_control_front": "Парктроник передний",
    "park_assistant": "*Парк-ассистент", "heated_seat_driver": "*Подогрев сиденья водителя",
    "heated_seat_passenger": "Подогрев сиденья пассажира", "steering_wheel_heated": "*Подогрев руля",
    "ventilated_front_seat": "*Вентиляция сидений", "memory_seat": "Память сидений",
    "driver_seat_electrically_adjustable": "Электрорегулировка сиденья", "keyless_entry": "*Keyless entry",
    "keyless_go": "*Keyless Go", "sunroof": "*Люк", "panoramic_roof": "*Панорамная крыша",
    "towbar": "Фаркоп", "blind_spot_warning": "*Контроль мёртвых зон",
    "active_lane_control_assistant": "Удержание полосы", "head_up_display": "*Head-Up дисплей",
    "distance_control": "*Адаптивный круиз", "wireless_device_charging": "Беспроводная зарядка",
    "automatic_heating_control": "Автоматический климат", "windscreen_heating": "Подогрев лобового стекла",
    "electric_tailgate": "Электро-багажник", "air_suspension": "Пневмоподвеска",
    "sport_suspension": "Спортивная подвеска", "bluetooth_interface": "Bluetooth",
    "touchscreen_monitor": "Сенсорный экран", "soundsystem": "Аудиосистема",
    "rain_sensor": "Датчик дождя", "automatic_dimlight_activation": "Автосвет",
    "led_headlights": "*LED фары", "xenon_headlights": "*Ксенон", "matrix_headlights": "*Matrix LED",
}

# поиск опций в тексте (для OLX, где нет списка комплектации)
TEXT_EQUIP = [
    (r"klimatronik|klimatyzacja automatyczna|klimatyzacja dwustrefowa|klima (?:auto|2-?strefow)", "*Климат-контроль"),
    (r"\bklimatyzacja\b|\bklima\b", "Кондиционер"),
    (r"nawigacj|\bnavi\b|\bgps\b", "*Навигация"),
    (r"kamera cofania|kamera tył|kamera parkowania", "*Камера заднего вида"),
    (r"kamera 360", "*Камера 360°"),
    (r"czujniki parkowania|czujnik[i]? cofania|\bpdc\b|parktronic", "Парктроники"),
    (r"tempomat aktywny|aktywny tempomat|\bacc\b|adaptacyjny tempomat", "*Адаптивный круиз"),
    (r"tempomat", "Круиз-контроль"),
    (r"skór|skórzan|alcantar", "*Кожаный салон"),
    (r"podgrzewane fotele|grzane fotele|podgrzewanie foteli", "*Подогрев сидений"),
    (r"podgrzewana kierownica|grzana kierownica", "*Подогрев руля"),
    (r"\bmatrix\b", "*Matrix LED"), (r"\bled\b", "*LED фары"), (r"xenon|ksenon|bi-?xenon", "*Ксенон"),
    (r"panoram", "*Панорамная крыша"), (r"szyberdach", "*Люк"),
    (r"keyless|bezkluczykow", "*Keyless"), (r"\bhak\b", "Фаркоп"),
    (r"carplay", "*Apple CarPlay"), (r"android auto", "*Android Auto"),
    (r"alufelg|felgi aluminiowe|\balu\b", "Литые диски"), (r"head-?up", "*Head-Up дисплей"),
    (r"martwego pola|blind spot", "*Контроль мёртвых зон"), (r"virtual cockpit|wirtualny kokpit|cyfrowe zegary", "*Цифровая приборка"),
    (r"elektryczna klapa|el\. klapa", "Электро-багажник"), (r"masaż", "Массаж сидений"),
]


async def fetch(l: dict) -> dict:
    """Возвращает {'photos': [...], 'description': str, 'equipment': {группа: [опции]}, 'details': {...}}."""
    key = f"det:{l['uid']}"
    cached = await db.cache_get(key, 12 * 3600)
    if cached:
        return cached
    res = {"photos": l.get("photo_list") or ([l["photo"]] if l.get("photo") else []),
           "description": l.get("description") or "", "equipment": {}, "details": {}}
    if l["source"] == "otomoto" and l.get("url"):
        page = await http_client.get(l["url"])
        m = NEXT_RE.search(page or "")
        if m:
            ad = json.loads(m.group(1))["props"]["pageProps"].get("advert") or {}
            photos = [p.get("url") for p in (ad.get("images") or {}).get("photos", []) if p.get("url")]
            if photos:
                res["photos"] = [p + ";s=800x600" if p.endswith("/image") else p for p in photos[:8]]
            res["description"] = unescape(TAG_RE.sub(" ", ad.get("description") or "")).strip() or res["description"]
            for g in ad.get("equipment") or []:
                group = GROUP_RU.get(g.get("key")) or GROUP_RU_PL.get(g.get("label"), g.get("label") or "Другое")
                res["equipment"][group] = [EQUIP_RU.get(v.get("key"), v.get("label")) for v in g.get("values", [])]
                # оригинальные польские названия — для текста объявления на продажу
                res.setdefault("equipment_pl", []).extend(v.get("label") for v in g.get("values", []) if v.get("label"))
            res["details"] = {d["key"]: d.get("value") for d in ad.get("details") or [] if d.get("key")}
    if not res["equipment"]:
        text = res["description"].lower()
        found = []
        for pat, name in TEXT_EQUIP:
            if re.search(pat, text) and name.lstrip("*") not in {f.lstrip("*") for f in found}:
                # «кондиционер» не пишем, если уже есть климат-контроль; обычный круиз — если есть адаптивный
                if name == "Кондиционер" and "*Климат-контроль" in found or name == "Круиз-контроль" and "*Адаптивный круиз" in found:
                    continue
                found.append(name)
        if found:
            res["equipment"]["📝 Из описания"] = found
    await db.cache_set(key, res)
    return res


def equipment_text(det: dict) -> tuple[str, int]:
    eq = det["equipment"]
    if not eq:
        return "Продавец не указал комплектацию — спроси список опций или VIN (по VIN видно заводскую комплектацию).", 0
    key_opts = sorted({o.lstrip("*") for opts in eq.values() for o in opts if o.startswith("*")})
    total = sum(len(v) for v in eq.values())
    level = "💎 богатая" if len(key_opts) >= 8 else "👍 средняя" if len(key_opts) >= 4 else "🔹 базовая"
    lines = [f"<b>Комплектация: {level}</b> ({total} опций, ключевых для продажи: {len(key_opts)})"]
    if key_opts:
        lines.append("⭐ " + ", ".join(key_opts))
    for group, opts in eq.items():
        rest = [o.lstrip("*") for o in opts]
        if len(", ".join(rest)) > 400:
            rest = rest[:15] + [f"…ещё {len(opts) - 15}"]
        lines.append(f"\n<b>{group}</b>: " + ", ".join(rest))
    return "\n".join(lines), len(key_opts)


def questions(l: dict, det: dict, flags: list[str] | None = None, found=None) -> list[str]:
    text = f"{l.get('title', '')} {l.get('version') or ''} {det.get('description', '')}".lower()
    q = ["Назовите VIN — проверю историю на historiapojazdu.gov.pl (пробег, ДТП, техосмотры).",
         "Сколько владельцев в Польше и с какого года машина в стране?",
         "Есть сервисная книжка или счета за обслуживание? Сколько ключей?",
         "До какого числа техосмотр (przegląd) и страховка OC?"]
    if l.get("business"):
        q.append("Фактура VAT или marża? Какая минимальная цена при быстрой покупке?")
    else:
        q.append("Почему продаёте и как давно машина у вас?")
    flags = flags or []
    if any("бездтп не указано" in f for f in flags) or "bezwypadk" not in text:
        q.append("Машина бездтп? Можно приехать с толщиномером — что крашено?")
    if any("регистрация PL" in f for f in flags):
        q.append("Машина зарегистрирована в Польше? Акциз и регистрация оплачены?")
    if (l.get("country_origin") or "pl") != "pl" or re.search(r"sprowadzon", text):
        q.append("Документы ввоза есть? Был ли отчёт Carfax/AutoDNA из страны происхождения?")
    km = l.get("mileage") or 0
    if km > 180000:
        q.append("Когда меняли ГРМ (ремень/цепь), сцепление и двухмассовый маховик?")
    if l.get("fuel") == "diesel":
        q.append("Сажевый фильтр DPF на месте (не вырезан)? Как работают EGR и форсунки? Есть ошибки?")
        if re.search(r"\bscr\b|adblue", text):
            q.append("Система AdBlue/SCR без ошибок?")
    if l.get("fuel") == "petrol" and re.search(r"tsi|tfsi|ecoboost|puretech|thp", text):
        q.append("Какой расход масла между заменами? Цепь/ремень ГРМ меняли (турбо-бензин)?")
    if l.get("fuel") == "lpg" or re.search(r"\blpg\b|gaz", text):
        q.append("Когда ставили газ, вписан ли в техпаспорт, когда последний сервис ГБО?")
    if l.get("gearbox") == "automatic":
        if re.search(r"\bdsg\b|s-?tronic|powershift|edc", text):
            q.append("Масло в DSG/роботе меняли? Были ремонты мехатроника или сцеплений? Рывки при трогании?")
        else:
            q.append("Масло в АКПП меняли? Есть толчки при переключениях?")
    if l.get("fuel") in ("hybrid", "electric"):
        q.append("Есть отчёт о состоянии батареи (SOH)? Гарантия на батарею ещё действует?")
    if re.search(r"4x4|quattro|4motion|xdrive|4matic|awd", text):
        q.append("Муфту полного привода (Haldex и т.п.) обслуживали?")
    if l.get("year") and l["year"] <= 2012:
        q.append("Есть ли коррозия на порогах, арках и днище?")
    for sev, ru in (found or [])[:2]:  # самые серьёзные проблемы из описания
        q.append(f"Что именно с «{ru}»? Есть диагностика или смета ремонта?" if sev >= 2
                 else f"Насколько серьёзно «{ru}»? Можно посмотреть вживую?")
    return q


async def pick_photo(l: dict, det: dict):
    """Первое фото, которое ещё не показывали в других предложениях (байты, хэш)."""
    import hashlib
    for url in (det.get("photos") or [])[:5]:
        data = await http_client.get_bytes(url)
        if not data or len(data) < 3000:
            continue
        h = hashlib.md5(data).hexdigest()
        if await db.photo_used_elsewhere(h, l["uid"]):
            continue
        await db.remember_photo(h, l["uid"])
        return data
    return None
