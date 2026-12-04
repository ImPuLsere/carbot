"""🩺 Проблемы машины, которые продавец сам указал в объявлении (польский текст), с оценкой серьёзности.

Серьёзность (цвет) — грубая цена ремонта в Польше:
  🟢 мелочь — до ~500 zł
  🟡 средне — ~500–2 000 zł
  🟠 серьёзно — ~2 000–6 000 zł
  🔴 очень дорого / риск — от ~6 000 zł
Совсем мёртвые машины (не на ходу, мотор/коробка под замену, после ДТП) отсеиваются ещё раньше в filters.py.
"""
import re

SEV_EMOJI = {0: "🟢", 1: "🟡", 2: "🟠", 3: "🔴"}
SEV_RU = {0: "мелочь", 1: "средне", 2: "серьёзно", 3: "очень дорого"}
PENALTY = {0: 2, 1: 5, 2: 10, 3: 18}  # минус к баллу «Качество»
LEGEND = "🟢 до ~500 zł · 🟡 ~0,5–2k · 🟠 ~2–6k · 🔴 от ~6k zł"

# (регулярка, название по-русски, серьёзность). Порядок важен: сначала конкретное, потом общее.
RULES = [
    # 🔴
    (r"skrzyni\w* (?:biegów |biegow )?(?:szarpie|kopie|ślizga|slizga|zgrzyta|wyje|buczy|do regeneracji)|"
     r"szarpie skrzyni|problem\w* ze skrzyni", "коробка передач (рывки/шумы)", 3),
    (r"uszczelk\w* pod głowic\w* (?:do|puści|pusci|uszkodz)|głowica do|glowica do|pęknięta głowica", "прокладка/ГБЦ", 3),
    (r"bierze olej|pali olej|ubywa oleju|żre olej|zre olej|kopci\b|dymi\b|niebieski dym", "расход масла / дымит", 3),
    (r"dziur\w* w (?:progach|podłodze|podlodze|nadwoziu)|przegnił|przegnil|zgniłe|zgnile|progi do wymiany",
     "сквозная ржавчина", 3),
    (r"silnik (?:hałasuje|halasuje|stuka|puka|traci moc|pracuje nierówno|pracuje nierowno|szarpie)|stuk\w* (?:w )?silnik",
     "мотор: стук / теряет мощность", 3),
    # 🟠
    (r"turb\w* (?:do wymiany|do regeneracji|świszcz|swiszcz|gwiżdż|gwizdz|wyje|piszczy)|"
     r"(?:wymiany|regeneracji) turb", "турбина", 2),
    (r"wtrysk\w* (?:do regeneracji|do wymiany|leją|leja|cieknie)|(?:regeneracji|wymiany) wtrysk", "форсунки", 2),
    (r"dwumas\w* (?:do wymiany|stuka|klekocze|hałasuje|halasuje)|(?:wymiany|wymiana) dwumas", "маховик (двухмасс.)", 2),
    (r"sprzęgł\w* (?:do wymiany|ślizga|slizga|pada)|sprzegl\w* (?:do wymiany|slizga)|wymiany sprzęgł",
     "сцепление", 2),
    (r"rozrząd\w* do wymiany|rozrzad\w* do wymiany|(?:wymiany|wymiana) rozrząd\w* (?:wkrótce|niedługo|zbliża|do zrobienia)|"
     r"zbliża się wymiana rozrząd|łańcuch\w* (?:do wymiany|hałasuje|grzechocze)", "ГРМ / цепь", 2),
    (r"\b(?:dpf|fap)\b (?:do\b|zapchan|wycięt|wyciet|usunięt|usuniet)|(?:wycięt|wyciet|usunięt|usuniet)\w* (?:dpf|fap)\b",
     "сажевый фильтр (DPF)", 2),
    (r"mechatronik\w* (?:do\b|uszkodz|padł|wymaga)", "мехатроник АКПП", 2),
    (r"pneumatyk\w* (?:do\b|siada|nie działa|nie dziala)|zawieszeni\w* pneumatyczn\w* do\b", "пневмоподвеска", 2),
    (r"do lakierowania|do malowania|do (?:poprawek )?blacharskich", "кузов под покраску", 2),
    # 🟡
    (r"\begr\b\w* (?:do\b|zapchan|zaślepion|zaslepion|wyłączon|wylaczon|wycięt|wyciet|uszkodz|nie działa)|"
     r"(?:zaślepion|zaslepion|wyłączon|wylaczon)\w* (?:zawór )?egr", "EGR (заглушен/неисправен)", 1),
    (r"check engine|kontrolk\w* (?:silnika |check )?(?:się )?(?:świeci|swieci|pali się|zapala)|(?:świeci|swieci) (?:się )?kontrolk",
     "горит лампа на панели", 1),
    (r"wyciek|cieknie|cieknący|poci się|poci sie|wycieka", "подтёки масла/жидкости", 1),
    (r"korozj|\brdza\b|\brdzy\b|rdzaw|ognisk\w* korozji", "ржавчина (рыжики)", 1),
    (r"\bstuki?\b|\bstuka\b|stukanie|\bpuka\b|zawieszeni\w* do (?:poprawy|wymiany|zrobienia)|wahacz\w* do wymiany|"
     r"amortyzator\w* do wymiany", "подвеска (стуки)", 1),
    (r"klim\w* (?:do nabicia|nie chłodzi|nie chlodzi|nie działa|nie dziala|do naprawy)|nie działa klim|nie dziala klim",
     "кондиционер", 1),
    (r"problem\w* z elektryk|nie działa (?:szyba|centralny|nawigacja|radio|czujnik|podgrzewanie)|"
     r"nie dziala (?:szyba|centralny|nawigacja|radio|czujnik|podgrzewanie)", "электрика", 1),
    (r"wspomagani\w* (?:do\b|cieknie|hałasuje)|maglownic\w* (?:do\b|cieknie|stuka|puka)", "рулевое / ГУР", 1),
    (r"wymaga (?:drobnych )?(?:napraw|nakładu|nakladu|wkładu|wkladu)|do poprawek|wymaga uwagi", "требует вложений", 1),
    # 🟢
    (r"(?:klocki|tarcze|hamulce)\w* do wymiany", "тормоза (колодки/диски)", 0),
    (r"opon\w* do wymiany", "шины", 0),
    (r"akumulator\w* do wymiany|słaby akumulator|slaby akumulator", "аккумулятор", 0),
    (r"\brys[ya]\b|\brysami\b|wgniece|wgnioty|obtarci|odprysk|zarysowa|ślady parking|slady parking", "царапины / вмятины", 0),
    (r"pęknięt\w* szyb|pekniet\w* szyb|szyb\w* pęknięt|szyb\w* pekniet|odprysk na szybie", "трещина стекла", 0),
    (r"przegląd\w* do zrobienia|przeglad\w* do zrobienia|brak (?:ważnego )?przeglądu|bez przeglądu|bez przegladu",
     "нужен техосмотр", 0),
    (r"(?:żarów|zarow)\w* do wymiany|przepalon\w*|lamp\w* do wymiany", "лампочки / фары", 0),
    (r"drobne (?:wady|usterki|uszkodzenia|mankamenty)", "мелкие недочёты", 0),
]
RULES = [(re.compile(rx), ru, sev) for rx, ru, sev in RULES]
NEG_BEFORE = re.compile(r"(?:\bnie|\bbez|\bbrak\w*|\bzero|\bżadn\w*|\bzadn\w*|\bnow[eyai]\w*|\bwymienion\w*|\bpo wymianie|\bpo regeneracji|\bzrobion\w*|\busunię\w*|\busunie\w*|\bnapraw[aie]\w*|\bpo naprawie)\s*(?:[\w,]+\s+){0,3}$")


def find(text: str) -> list[tuple[int, str]]:
    """[(серьёзность, название)] от самого серьёзного. Отрицания («bez rdzy», «nowe klocki») не считаются."""
    text = (text or "").lower()
    found, used = {}, []
    for rx, ru, sev in RULES:
        for m in rx.finditer(text):
            if any(a <= m.start() < b for a, b in used):  # это место уже объяснено правилом выше
                continue
            if NEG_BEFORE.search(text[max(0, m.start() - 45):m.start()]):
                continue
            used.append((m.start(), m.end()))
            found[ru] = max(found.get(ru, -1), sev)
    return sorted(((s, ru) for ru, s in found.items()), key=lambda x: (-x[0], x[1]))


def penalty(items) -> int:
    return sum(PENALTY[s] for s, _ in items[:4])


def short(items, limit=4) -> str:
    """«🩺 🟠 турбина · 🟢 шины» — для карточки предложения."""
    if not items:
        return "🩺 Проблем в описании не указано"
    more = f" · ещё {len(items) - limit}" if len(items) > limit else ""
    return "🩺 " + " · ".join(f"{SEV_EMOJI[s]} {ru}" for s, ru in items[:limit]) + more


def detailed(items) -> str:
    """Подробно — для экрана «Комплектация и вопросы»."""
    if not items:
        return "🩺 <b>Проблемы</b>: продавец ничего не указал (это не значит, что их нет — проверь на осмотре)."
    lines = ["🩺 <b>Проблемы, которые указал продавец</b>"]
    lines += [f"{SEV_EMOJI[s]} {ru} — {SEV_RU[s]}" for s, ru in items]
    lines.append(LEGEND)
    return "\n".join(lines)
