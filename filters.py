"""Жёсткие фильтры и разбор текста объявления (польский)."""
import re

import defects

NEG_WINDOW = 14  # «nie był po wypadku», «nieuszkodzony» — отрицание прямо перед словом

RE = {
    "anglik": re.compile(r"anglik|kierownic\w* po prawej|po prawej stronie|\bz anglii\b|\bwersja uk\b|\bangielsk\w*|\brhd\b"),
    "not_runs": re.compile(r"nie odpala|nie jeździ|nie jezdzi|niesprawn|na części|na czesci|uszkodzon\w* silnik|"
                           r"silnik do (?:remontu|naprawy|wymiany)|zatart|na lawet|nie na chodzie|bez silnika|"
                           r"skrzynia do (?:naprawy|wymiany|remontu)|uszkodzon\w* skrzyni|nie jest na chodzie"),
    "accident": re.compile(r"po wypadku|powypadkow|po szkodzie|po kolizji|uszkodzon|po dachowaniu|po zalaniu|"
                           r"zalany|po gradobiciu|po pożarze|spalon|do naprawy blacharsk|uszkodzenia"),
    "unregistered": re.compile(r"do rejestracji|do opłat|do oplat|niezarejestrowan|nie zarejestrowan|bez opłat|"
                               r"na (?:niemieckich|obcych|zagranicznych|czeskich|litewskich|holenderskich|belgijskich|francuskich) "
                               r"(?:numerach|tablicach|blachach)|tablice (?:niemieckie|zagraniczne)"),
    "no_accident_pos": re.compile(r"bezwypadk|nie był\w* (?:po )?(?:wypadk|szkod|kolizj)|bez wypadk"),
    "registered_pos": re.compile(r"zarejestrowan|opłacon|oplacon|polskie tablice|na polskich (?:numerach|tablicach)|"
                                 r"salon polska|z polskiego salonu|kupion\w* w polskim salonie|w polsce od"),
    "service": re.compile(r"serwisowan|\baso\b|książk\w* serwis|ksiazk\w* serwis|historia serwis"),
    "first_owner": re.compile(r"pierwszy właściciel|pierwszy wlasciciel|1 właściciel|jeden właściciel"),
    "fresh_import": re.compile(r"sprowadzon|świeżo sprowadz|swiezo sprowadz"),
}


def _hits(key, text):
    """Совпадения без отрицания перед ними."""
    out = []
    for m in RE[key].finditer(text):
        before = text[max(0, m.start() - NEG_WINDOW):m.start()]
        if re.search(r"\bnie\s*$|nie$|\bbez\s*$|\bbrak\s*$", before):
            continue
        out.append(m.group(0))
    return out


def check(l: dict, p: dict):
    """Возвращает (ok, причина_отказа | None, флаги[], дельта_качества)."""
    text = f"{l.get('title', '')} {l.get('description', '')}".lower()
    flags, dq = [], 0

    # продавец
    seller = p.get("seller", "business")
    if seller == "business" and not l.get("business"):
        return False, "частник", flags, 0
    if seller == "private" and l.get("business"):
        return False, "фирма", flags, 0

    # англики — всегда в мусор
    if l.get("rhd") or (l.get("country_origin") or "").lower() in ("gb", "uk") or _hits("anglik", text):
        return False, "англик", flags, 0
    if l.get("damaged"):
        return False, "повреждён", flags, 0
    if _hits("not_runs", text):
        return False, "не на ходу", flags, 0
    if _hits("accident", text) and not RE["no_accident_pos"].search(text):
        return False, "после ДТП/повреждения", flags, 0
    if _hits("unregistered", text):
        return False, "не зарегистрирован в PL", flags, 0

    # бездтп
    if l.get("no_accident") or RE["no_accident_pos"].search(text):
        flags.append("✅ бездтп")
        dq += 4
    else:
        flags.append("❓ бездтп не указано")
        dq -= 8

    # регистрация в Польше
    if l.get("registered_pl") or _hits("registered_pos", text):
        flags.append("✅ на польских номерах")
    else:
        flags.append("❓ регистрация PL не указана")
        dq -= 8
        if _hits("fresh_import", text):
            dq -= 4

    if _hits("service", text):
        flags.append("🔧 сервисная история")
        dq += 5
    if _hits("first_owner", text):
        flags.append("👤 первый владелец")
        dq += 4
    found = defects.find(text)  # поломки, которые указал продавец, с цветом серьёзности
    flags.append(defects.short(found))
    dq -= defects.penalty(found)
    if l.get("cepik"):
        flags.append("✅ CEPIK проверен")
        dq += 4
    return True, None, flags, dq


def engine_ok(l: dict, p: dict) -> bool:
    if p.get("cap_from") and l.get("capacity") and not (p["cap_from"] <= l["capacity"] <= p["cap_to"]):
        return False
    if p.get("power") and l.get("power") and abs(l["power"] - p["power"]) > 10:
        return False
    return True
