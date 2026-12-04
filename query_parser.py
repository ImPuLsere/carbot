"""Разбор свободного запроса («шкода октавия дизель 2015-2018 до 40 тысяч автомат») в параметры поиска."""
import difflib
import re

import catalog

TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґ",
              ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t",
               "u", "f", "h", "ts", "ch", "sh", "sh", "", "i", "", "e", "iu", "ia", "i", "i", "e", "g"]))

MAKE_ALIAS = {
    "фольксваген": "volkswagen", "фольцваген": "volkswagen", "фольк": "volkswagen", "фольц": "volkswagen",
    "вв": "volkswagen", "vw": "volkswagen", "шкода": "skoda", "ауди": "audi", "бмв": "bmw", "бэха": "bmw",
    "мерседес": "mercedes-benz", "мерс": "mercedes-benz", "опель": "opel", "форд": "ford", "тойота": "toyota",
    "рено": "renault", "пежо": "peugeot", "ситроен": "citroen", "киа": "kia", "кия": "kia", "хендай": "hyundai",
    "хюндай": "hyundai", "хундай": "hyundai", "хёндай": "hyundai", "ниссан": "nissan", "мазда": "mazda",
    "хонда": "honda", "вольво": "volvo", "сеат": "seat", "фиат": "fiat", "мицубиси": "mitsubishi",
    "митсубиси": "mitsubishi", "сузуки": "suzuki", "дачия": "dacia", "дача": "dacia", "дачиа": "dacia",
    "лексус": "lexus", "мини": "mini", "субару": "subaru", "порше": "porsche", "джип": "jeep", "тесла": "tesla",
    "купра": "cupra", "альфа": "alfa-romeo", "ягуар": "jaguar", "ленд": "land-rover", "рендж": "land-rover",
    "шевроле": "chevrolet", "смарт": "smart", "инфинити": "infiniti", "лянча": "lancia",
}
MODEL_ALIAS = {
    "гольф": "golf", "пассат": "passat", "поло": "polo", "тигуан": "tiguan", "туран": "touran", "шаран": "sharan",
    "кадди": "caddy", "транспортер": "transporter", "октавия": "octavia", "фабия": "fabia", "суперб": "superb",
    "рапид": "rapid", "кодиак": "kodiaq", "карок": "karoq", "астра": "astra", "корса": "corsa",
    "инсигния": "insignia", "зафира": "zafira", "мокка": "mokka", "фокус": "focus", "фиеста": "fiesta",
    "мондео": "mondeo", "куга": "kuga", "галакси": "galaxy", "королла": "corolla", "авенсис": "avensis",
    "ярис": "yaris", "рав": "rav4", "клио": "clio", "меган": "megane", "сценик": "scenic", "каптур": "captur",
    "логан": "logan", "сандеро": "sandero", "дастер": "duster", "спортейдж": "sportage", "спортаж": "sportage",
    "сид": "ceed", "сиид": "ceed", "туссан": "tucson", "туксон": "tucson", "кашкай": "qashqai", "жук": "juke",
    "цивик": "civic", "аккорд": "accord", "леон": "leon", "ибица": "ibiza", "атека": "ateca", "партнер": "partner",
    "берлинго": "berlingo", "тальянт": "talisman", "кангу": "kangoo", "трафик": "trafic", "аутлендер": "outlander",
    "аутбек": "outback", "форестер": "forester", "свифт": "swift", "витара": "vitara", "панда": "panda",
}
NUM_WORDS = {"тройка": "seria-3", "трешка": "seria-3", "пятерка": "seria-5", "пятёрка": "seria-5",
             "семерка": "seria-7", "семёрка": "seria-7"}


LETTERS = {"це": "c", "цэ": "c", "си": "c", "ц": "c", "c": "c", "а": "a", "a": "a", "бэ": "b", "б": "b", "b": "b",
           "е": "e", "э": "e", "e": "e", "эс": "s", "с": "s", "s": "s", "гэ": "g", "же": "g", "g": "g", "вэ": "v",
           "в": "v", "v": "v", "эм": "m", "м": "m", "m": "m", "икс": "x", "x": "x", "тэ": "t", "t": "t"}
BODY = [(r"седан|лимузин|limousine|sedan", ("limousine", "sedan", "limuzyna")),
        (r"универсал|авант|avant|комби|kombi|variant|вариант|туринг|touring|эстейт", ("avant", "kombi", "variant", "combi", "touring", "estate", "sw", "sportswagon")),
        (r"хэтчбек|хетчбек|sportback|спортбек|hatchback", ("sportback", "hatchback")),
        (r"купе|coupe", ("coupe",)), (r"кабрио|cabrio", ("cabrio", "cabriolet"))]


def _family(tokens, models, text):
    """«а4» → самый популярный из A4 Avant / A4 Limousine (или тот кузов, что назван в запросе)."""
    for tok in tokens:
        tok = phon(translit(tok))
        if len(tok) < 2:
            continue
        fam = [x for x in models if phon(x["id"]).startswith(tok) and x["id"].split("-")[0] and
               phon(x["id"].split("-")[0]) == tok]
        if not fam:
            continue
        for pat, suffixes in BODY:
            if re.search(pat, text):
                hit = [x for x in fam if any(s in x["id"] for s in suffixes)]
                if hit:
                    return max(hit, key=lambda x: x["count"])["id"]
        return max(fam, key=lambda x: x["count"])["id"]
    return None


ENDINGS = re.compile(r"(ией|ию|ия|ии|ую|ой|ом|ою|ей|ам|ах|ов|у|а|е|и|ы|ю|я|ь)$")


def stem(w):
    return ENDINGS.sub("", w) if len(w) > 4 and re.search(r"[а-я]", w) else w


def lookup(w, table):
    """Словарь с учётом падежей: «шкоду», «октавию», «фольксвагена»."""
    if w in table:
        return table[w]
    sw = stem(w)
    for k, v in table.items():
        if stem(k) == sw:
            return v
    return None


def translit(s):
    return "".join(TR.get(ch, ch) for ch in s.lower())


def phon(s):
    s = s.lower().replace("-", "").replace(" ", "")
    for a, b in (("sch", "sh"), ("ck", "k"), ("ph", "f"), ("c", "k"), ("q", "k"), ("w", "v"), ("x", "ks"),
                 ("y", "i"), ("j", "i"), ("ts", "z"), ("h", ""), ("ia", "a"), ("iu", "u")):
        s = s.replace(a, b)
    return s


def _best(token_variants, items, cutoff=0.78):
    """Лучшее совпадение по фонетике среди items [{'id','name'}]."""
    index = {}
    for it in items:
        for key in {phon(it["name"]), phon(it["id"])}:
            index.setdefault(key, it)
    best, score = None, 0.0
    for t in token_variants:
        pt = phon(t)
        if len(pt) < 2:
            continue
        if pt in index:
            return index[pt], 1.0
        for m in difflib.get_close_matches(pt, list(index), n=1, cutoff=cutoff):
            r = difflib.SequenceMatcher(None, pt, m).ratio()
            if r > score:
                best, score = index[m], r
    return best, score


def _num(s):
    return int(re.sub(r"\D", "", s)) if re.search(r"\d", s) else None


async def parse(text: str) -> dict:
    t = text.lower().replace("ё", "е")
    t = re.sub(r"(\d)\s+(\d{3})\b", r"\1\2", t)  # «40 000» -> «40000»
    p = {}
    words = re.findall(r"[a-zа-яіїє0-9\-]+", t)

    # --- марка ---
    make = None
    for w in words:
        make = lookup(w, MAKE_ALIAS)
        if make:
            break
    makes = await catalog.makes()
    if not make:
        cand = [w for w in words if len(w) >= 3 and not w.isdigit()]
        variants = cand + [translit(w) for w in cand] + [f"{a} {b}" for a, b in zip(cand, cand[1:])]
        it, sc = _best(variants, makes, cutoff=0.8)
        make = it["id"] if it else None
    if not make:  # «хочу кашкай» — марку угадываем по модели
        for w in words:
            mid = lookup(w, MODEL_ALIAS)
            if mid:
                for mk, models in (await catalog.get())["models"].items():
                    if any(x["id"] == mid or x["id"].startswith(mid + "-") for x in models):
                        make = mk
                        break
            if make:
                break
    if make:
        p["make"] = make
        p["make_name"] = next((m["name"] for m in makes if m["id"] == make), make)

    # --- модель ---
    if make:
        models = await catalog.models(make)
        mid = None
        for w in words:
            mid = lookup(w, NUM_WORDS) or lookup(w, MODEL_ALIAS)
            if mid:
                break
        m = re.search(r"\b(\d)\s*(?:серии|серия|series|er\b)", t)
        if not mid and m:
            mid = f"seria-{m.group(1)}"
        m = re.search(r"(?:^|\s)(" + "|".join(sorted(LETTERS, key=len, reverse=True)) + r")\s*[- ]?класс", t)
        if not mid and m:
            letter = LETTERS[m.group(1)]
            hit = next((x for x in models if x["name"].lower() == f"klasa {letter}"), None)
            mid = hit["id"] if hit else None
        if not mid:
            # «а4», «ку5», «х5», «cx-5», «3» у мазды
            fixed = re.sub(r"\bку(\d)", r"q\1", t)
            fixed = re.sub(r"\b[хx](\d)", r"x\1", fixed)
            fixed = re.sub(r"\bсх[- ]?(\d)", r"cx-\1", fixed)
            toks = re.findall(r"[a-zа-я0-9\-]+", fixed)
            make_tokens = {make, p.get("make_name", "").lower(), *[k for k, v in MAKE_ALIAS.items() if v == make]}
            toks = [x for x in toks if x not in make_tokens]
            variants = toks + [translit(x) for x in toks] + [translit(f"{a}{b}") for a, b in zip(toks, toks[1:])]
            it, sc = _best(variants, models, cutoff=0.8)
            mid = it["id"] if it else None
            if not mid:
                mid = _family(variants, models, t)
        if mid and not any(x["id"] == mid for x in models):
            mid = _family([mid], models, t)
        if mid and any(x["id"] == mid for x in models):
            p["model"] = mid
            p["model_name"] = next(x["name"] for x in models if x["id"] == mid)

    # --- годы ---
    yrs = [int(y) for y in re.findall(r"\b(19[89]\d|20[0-3]\d)\b(?!\s*(?:тыс|000|км|km|зл|pln|евро))", t)]
    if len(yrs) >= 2:
        p["year_from"], p["year_to"] = min(yrs[:2]), max(yrs[:2])
    elif len(yrs) == 1:
        if re.search(rf"(?:до|по)\s+{yrs[0]}", t):
            p["year_to"] = yrs[0]
        else:  # «от 2015», «2015 года» — считаем «не старше»
            p["year_from"] = yrs[0]

    # --- деньги и пробег ---
    for m in re.finditer(r"(?:(от|до|за|бюджет|около|в районе)\s+)?(\d+(?:[.,]\d+)?)\s*(тысяч\w*|тыс\.?|к\b|k\b|000)?\s*"
                         r"(км|km|кило\w*|пробег\w*|злот\w*|зл\b|pln|евро)?", t):
        word, num, mult, unit = m.groups()
        if not num:
            continue
        val = float(num.replace(",", "."))
        if mult:
            val *= 1000
        val = int(val)
        ctx = t[max(0, m.start() - 15):m.start()]
        if val in yrs or val < 1000:
            continue
        is_km = bool(unit and re.match(r"км|km|кило|пробег", unit)) or "пробег" in ctx
        if is_km:
            p["mileage_to"] = val
        elif word == "от":
            p["price_from"] = val
        elif 1000 <= val <= 2_000_000:
            p.setdefault("price_to", val) if word != "до" else p.update(price_to=val)
    # «30-40 тысяч»
    m = re.search(r"(\d+)\s*[-–]\s*(\d+)\s*(тысяч\w*|тыс|к\b|k\b)", t)
    if m and "км" not in t[m.end():m.end() + 6]:
        p["price_from"], p["price_to"] = int(m.group(1)) * 1000, int(m.group(2)) * 1000

    # --- мотор ---
    m = re.search(r"\b([1-6])[.,]([0-9])\b", t)
    if m:
        cap = int(m.group(1)) * 1000 + int(m.group(2)) * 100
        p["cap_from"], p["cap_to"] = cap - 60, cap + 60
        p["engine_label"] = f"{m.group(1)}.{m.group(2)}"
    m = re.search(r"(\d{2,3})\s*(?:л\.?с|лошад|коней|km\b|hp\b|кобыл)", t)
    if m:
        p["power"] = int(m.group(1))
    if re.search(r"дизел|tdi|cdi|hdi|dci|crdi|тди|\bd\b|дизел", t):
        p["fuel"] = "diesel"
    elif re.search(r"гибрид|hybrid", t):
        p["fuel"] = "hybrid"
    elif re.search(r"электр|electric", t):
        p["fuel"] = "electric"
    elif re.search(r"\bгаз|lpg|гбо|пропан", t):
        p["fuel"] = "lpg"
    elif re.search(r"бензин|tsi|tfsi|тси|mpi", t):
        p["fuel"] = "petrol"
    if re.search(r"автомат|акпп|dsg|дсг|вариатор|робот|automat", t):
        p["gearbox"] = "automatic"
    elif re.search(r"механик|мкпп|ручк|manual", t):
        p["gearbox"] = "manual"
    if re.search(r"частник|частн", t):
        p["seller"] = "private"
    elif re.search(r"все продавц|любой продав|и частник\w* и", t):
        p["seller"] = "all"
    elif re.search(r"фирм|перекуп|дилер|салон|комис", t):
        p["seller"] = "business"
    return p


def merge(prev: dict | None, new: dict) -> dict:
    """«а теперь автомат и до 50 тысяч» — уточнение прошлого запроса, если марку не назвали."""
    if not prev or new.get("make"):
        return new
    out = dict(prev)
    out.update(new)
    return out
