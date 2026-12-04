import json
import time

import aiosqlite

from config import DB_PATH, DEFAULTS, OWNER_ID

_db: aiosqlite.Connection | None = None

# listings — общая база рынка (цены, аналоги); user_listings — что видел и оценил каждый человек
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS searches(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, params TEXT,
  active INTEGER DEFAULT 1, created_at REAL, last_run REAL);
CREATE TABLE IF NOT EXISTS listings(
  uid TEXT PRIMARY KEY, source TEXT, url TEXT, title TEXT, make TEXT, model TEXT,
  year INTEGER, mileage INTEGER, fuel TEXT, capacity INTEGER, power INTEGER, gearbox TEXT,
  price INTEGER, business INTEGER, created_at TEXT, first_seen REAL, last_seen REAL,
  data TEXT, checked_price INTEGER, score REAL, search_id INTEGER,
  sent INTEGER DEFAULT 0, sent_at REAL, feedback INTEGER, features TEXT);
CREATE INDEX IF NOT EXISTS ix_l_model ON listings(make, model, fuel, year);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, value TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS photos(hash TEXT PRIMARY KEY, uid TEXT);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, joined REAL);
CREATE TABLE IF NOT EXISTS user_listings(
  user_id INTEGER, uid TEXT, checked_price INTEGER, score REAL, features TEXT,
  sent INTEGER DEFAULT 0, sent_at REAL, feedback INTEGER, PRIMARY KEY(user_id, uid));
-- что отсеял фильтр конкретного поиска (у другого поиска того же человека фильтры другие)
CREATE TABLE IF NOT EXISTS search_rejects(
  search_id INTEGER, uid TEXT, price INTEGER, PRIMARY KEY(search_id, uid));
CREATE TABLE IF NOT EXISTS deals(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, uid TEXT, title TEXT, url TEXT,
  make TEXT, model TEXT, year INTEGER, status TEXT, ask_price INTEGER, market INTEGER,
  buy_price INTEGER, sell_price INTEGER, costs INTEGER DEFAULT 0, notes TEXT DEFAULT '',
  created REAL, updated REAL, bought_at REAL, sold_at REAL, remind_at REAL, remind_text TEXT);
CREATE INDEX IF NOT EXISTS ix_deals_user ON deals(user_id, status);
-- журнал: кто что искал (сохранённые поиски, голос/текст, пауза/удаление)
CREATE TABLE IF NOT EXISTS search_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, user_id INTEGER, kind TEXT,
  search_id INTEGER, text TEXT, params TEXT, found INTEGER, sent INTEGER);
CREATE INDEX IF NOT EXISTS ix_slog_user ON search_log(user_id, ts);
-- удобные представления для просмотра базы
DROP VIEW IF EXISTS v_searches;
CREATE VIEW v_searches AS
  SELECT s.id, s.user_id, COALESCE(u.name, '?') AS user_name, u.username, s.name, s.active,
         datetime(s.created_at, 'unixepoch', 'localtime') AS created, datetime(s.last_run, 'unixepoch', 'localtime') AS last_run,
         s.params
  FROM searches s LEFT JOIN users u ON u.id = s.user_id;
DROP VIEW IF EXISTS v_search_log;
CREATE VIEW v_search_log AS
  SELECT l.id, datetime(l.ts, 'unixepoch', 'localtime') AS time, l.user_id, COALESCE(u.name, '?') AS user_name,
         l.kind, l.search_id, l.text, l.found, l.sent, l.params
  FROM search_log l LEFT JOIN users u ON u.id = l.user_id;
DROP VIEW IF EXISTS v_users;
CREATE VIEW v_users AS
  SELECT u.id, u.name, u.username, datetime(u.joined, 'unixepoch', 'localtime') AS joined,
         (SELECT COUNT(*) FROM searches s WHERE s.user_id = u.id AND s.active = 1) AS active_searches,
         (SELECT COUNT(*) FROM search_log l WHERE l.user_id = u.id) AS log_entries,
         (SELECT COUNT(*) FROM user_listings x WHERE x.user_id = u.id AND x.sent = 1) AS offers_sent,
         (SELECT COUNT(*) FROM deals d WHERE d.user_id = u.id) AS garage
  FROM users u;
"""
USER_KEYS = ("interval", "threshold", "disc_min", "disc_max", "quiet")  # у каждого свои


async def photo_used_elsewhere(h, uid):
    cur = await _db.execute("SELECT uid FROM photos WHERE hash=?", (h,))
    r = await cur.fetchone()
    return r is not None and r["uid"] != uid


async def remember_photo(h, uid):
    await _db.execute("INSERT OR IGNORE INTO photos(hash, uid) VALUES(?,?)", (h, uid))
    await _db.commit()


async def init():
    global _db
    _db = await aiosqlite.connect(DB_PATH)
    _db.row_factory = aiosqlite.Row
    await _db.executescript(SCHEMA)
    await _db.commit()
    await _migrate_v3()
    # v4.2: журнал поисков пустой — переносим туда уже сохранённые поиски
    if not (await (await _db.execute("SELECT 1 FROM search_log LIMIT 1")).fetchone()):
        await _db.execute("INSERT INTO search_log(ts, user_id, kind, search_id, text, params) "
                          "SELECT created_at, user_id, 'saved', id, name, params FROM searches")
        await _db.commit()
    # v4.4: отказы фильтра раньше писались на человека и прятали объявление от его других поисков.
    # Сбрасываем такие отметки один раз — объявления проверятся заново, отказы лягут в search_rejects.
    if not await get_setting("v44_reset"):
        await _db.execute("DELETE FROM user_listings WHERE sent=0 AND feedback IS NULL AND score=0")
        await set_setting("v44_reset", 1)


async def _migrate_v3():
    """v3.0: бот для нескольких людей. Всё, что было до этого, отдаём владельцу."""
    cur = await _db.execute("PRAGMA table_info(searches)")
    if "user_id" in [r["name"] for r in await cur.fetchall()]:
        return
    await _db.execute("ALTER TABLE searches ADD COLUMN user_id INTEGER")
    owner = await owner_id()
    if owner:
        await _db.execute("UPDATE searches SET user_id=?", (owner,))
        await _db.execute(
            "INSERT OR IGNORE INTO user_listings(user_id, uid, checked_price, score, features, sent, sent_at, feedback) "
            "SELECT ?, uid, checked_price, score, features, sent, sent_at, feedback FROM listings "
            "WHERE checked_price IS NOT NULL OR sent=1 OR feedback IS NOT NULL", (owner,))
        for k in USER_KEYS:
            cur = await _db.execute("SELECT value FROM settings WHERE key=?", (k,))
            r = await cur.fetchone()
            if r:
                await _db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?,?)", (f"u{owner}:{k}", r["value"]))
        await _db.execute("INSERT OR IGNORE INTO users(id, name, joined) VALUES(?, 'владелец', ?)", (owner, time.time()))
    await _db.commit()


async def close():
    if _db:
        await _db.close()


# ---------- настройки ----------
async def get_setting(key, default=None):
    cur = await _db.execute("SELECT value FROM settings WHERE key=?", (key,))
    row = await cur.fetchone()
    if row is None:
        return DEFAULTS.get(key, default)
    try:
        return json.loads(row["value"])
    except ValueError:
        return row["value"]


async def set_setting(key, value):
    await _db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value)))
    await _db.commit()


async def incr_setting(key, n=1):
    v = int(await get_setting(key, 0) or 0) + n
    await set_setting(key, v)
    return v


async def get_user_setting(user, key):
    v = await get_setting(f"u{user}:{key}")
    return DEFAULTS[key] if v is None else v


async def set_user_setting(user, key, value):
    await set_setting(f"u{user}:{key}", value)


async def owner_id():
    """Владелец — из .env или тот, кто первым нажал /start."""
    return OWNER_ID or int(await get_setting("owner_id", 0) or 0)


# ---------- пользователи ----------
async def add_user(uid, name, username):
    """True — человек пришёл впервые."""
    cur = await _db.execute("INSERT OR IGNORE INTO users(id, name, username, joined) VALUES(?,?,?,?)",
                            (uid, name, username, time.time()))
    await _db.commit()
    return cur.rowcount > 0


async def list_users():
    cur = await _db.execute(
        "SELECT u.*, (SELECT COUNT(*) FROM searches s WHERE s.user_id=u.id) searches, "
        "(SELECT COUNT(*) FROM user_listings ul WHERE ul.user_id=u.id AND ul.sent=1) sent "
        "FROM users u ORDER BY joined")
    return [dict(r) for r in await cur.fetchall()]


# ---------- кэш ----------
async def cache_get(key, max_age):
    cur = await _db.execute("SELECT value, ts FROM cache WHERE key=?", (key,))
    row = await cur.fetchone()
    if row and time.time() - row["ts"] < max_age:
        return json.loads(row["value"])
    return None


async def cache_set(key, value):
    await _db.execute("INSERT INTO cache(key,value,ts) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts",
                      (key, json.dumps(value, ensure_ascii=False), time.time()))
    await _db.commit()


# ---------- поиски ----------
async def add_search(user, name, params):
    cur = await _db.execute("INSERT INTO searches(user_id, name, params, active, created_at) VALUES(?,?,?,1,?)",
                            (user, name, json.dumps(params, ensure_ascii=False), time.time()))
    await _db.commit()
    await log_search(user, "saved", name, params, search_id=cur.lastrowid)
    return cur.lastrowid


async def log_search(user, kind, text=None, params=None, search_id=None, found=None, sent=None):
    """kind: saved — сохранил поиск, voice/text — запрос голосом/текстом, paused/resumed/deleted."""
    await _db.execute("INSERT INTO search_log(ts, user_id, kind, search_id, text, params, found, sent) "
                      "VALUES(?,?,?,?,?,?,?,?)",
                      (time.time(), user, kind, search_id, text,
                       json.dumps(params, ensure_ascii=False) if params is not None else None, found, sent))
    await _db.commit()


def _search_row(r):
    return {"id": r["id"], "user_id": r["user_id"], "name": r["name"], "params": json.loads(r["params"]),
            "active": r["active"], "last_run": r["last_run"]}


async def list_searches(user=None, active_only=False):
    """user=None — поиски всех людей (для расписания)."""
    where, args = [], []
    if user is not None:
        where.append("user_id=?")
        args.append(user)
    if active_only:
        where.append("active=1")
    q = "SELECT * FROM searches" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id"
    cur = await _db.execute(q, args)
    return [_search_row(r) for r in await cur.fetchall()]


async def get_search(sid, user=None):
    """С user — только если поиск принадлежит этому человеку."""
    cur = await _db.execute("SELECT * FROM searches WHERE id=?", (sid,))
    r = await cur.fetchone()
    if not r or (user is not None and r["user_id"] != user):
        return None
    return _search_row(r)


async def toggle_search(sid, user):
    cur = await _db.execute("UPDATE searches SET active=1-active WHERE id=? AND user_id=?", (sid, user))
    await _db.commit()
    if cur.rowcount:
        r = await (await _db.execute("SELECT name, active FROM searches WHERE id=?", (sid,))).fetchone()
        await log_search(user, "resumed" if r["active"] else "paused", r["name"], search_id=sid)


async def delete_search(sid, user):
    r = await (await _db.execute("SELECT name FROM searches WHERE id=? AND user_id=?", (sid, user))).fetchone()
    await _db.execute("DELETE FROM searches WHERE id=? AND user_id=?", (sid, user))
    if r:
        await _db.execute("DELETE FROM search_rejects WHERE search_id=?", (sid,))
    await _db.commit()
    if r:
        await log_search(user, "deleted", r["name"], search_id=sid)


async def touch_search(sid):
    await _db.execute("UPDATE searches SET last_run=? WHERE id=?", (time.time(), sid))
    await _db.commit()


# ---------- объявления (общая база рынка) ----------
COLS = ["source", "url", "title", "make", "model", "year", "mileage", "fuel", "capacity", "power", "gearbox",
        "price", "business", "created_at"]


async def upsert_listing(l: dict, search_id=None):
    """Сохраняет объявление. Возвращает True, если оно новое для базы."""
    cur = await _db.execute("SELECT 1 FROM listings WHERE uid=?", (l["uid"],))
    old = await cur.fetchone()
    now = time.time()
    vals = [l.get(c) for c in COLS]
    data = json.dumps(l, ensure_ascii=False)
    if old is None:
        await _db.execute(
            f"INSERT INTO listings(uid,{','.join(COLS)},first_seen,last_seen,data,search_id) VALUES(?,{','.join('?' * len(COLS))},?,?,?,?)",
            [l["uid"], *vals, now, now, data, search_id])
    else:
        await _db.execute(
            f"UPDATE listings SET {','.join(c + '=?' for c in COLS)}, last_seen=?, data=? WHERE uid=?",
            [*vals, now, data, l["uid"]])
    return old is None


async def commit():
    await _db.commit()


async def comps(make, model, fuel, year, exclude_uid, year_span=1, days=60):
    """Цены похожих машин за последние N дней (для медианы рынка)."""
    since = time.time() - days * 86400
    q = ("SELECT price, year, mileage, capacity, power FROM listings WHERE make=? AND model=? AND price>1000 "
         "AND year BETWEEN ? AND ? AND last_seen>? AND uid<>?")
    args = [make, model, year - year_span, year + year_span, since, exclude_uid]
    if fuel:
        q += " AND fuel=?"
        args.append(fuel)
    cur = await _db.execute(q, args)
    return [dict(r) for r in await cur.fetchall()]


async def get_listing(uid):
    cur = await _db.execute("SELECT * FROM listings WHERE uid=?", (uid,))
    r = await cur.fetchone()
    return dict(r) if r else None


# ---------- что видел и оценил каждый человек ----------
async def user_state(user, uid):
    cur = await _db.execute("SELECT checked_price, sent FROM user_listings WHERE user_id=? AND uid=?", (user, uid))
    r = await cur.fetchone()
    return dict(r) if r else None


async def mark_checked(user, uid, price, score, features):
    await _db.execute(
        "INSERT INTO user_listings(user_id, uid, checked_price, score, features) VALUES(?,?,?,?,?) "
        "ON CONFLICT(user_id, uid) DO UPDATE SET checked_price=excluded.checked_price, score=excluded.score, "
        "features=excluded.features", (user, uid, price, score, json.dumps(features)))


async def rejected_price(sid, uid):
    cur = await _db.execute("SELECT price FROM search_rejects WHERE search_id=? AND uid=?", (sid, uid))
    r = await cur.fetchone()
    return r["price"] if r else None


async def mark_rejected(sid, uid, price):
    await _db.execute("INSERT INTO search_rejects(search_id, uid, price) VALUES(?,?,?) "
                      "ON CONFLICT(search_id, uid) DO UPDATE SET price=excluded.price", (sid, uid, price))


async def mark_sent(user, uid):
    await _db.execute("UPDATE user_listings SET sent=1, sent_at=? WHERE user_id=? AND uid=?", (time.time(), user, uid))
    await _db.commit()


async def is_duplicate_sent(user, l):
    """Та же машина уже приходила этому человеку с другого сайта (одинаковые цена/год/пробег)."""
    if not l.get("mileage"):
        return False
    cur = await _db.execute(
        "SELECT 1 FROM user_listings ul JOIN listings l ON l.uid=ul.uid WHERE ul.user_id=? AND ul.sent=1 "
        "AND l.uid<>? AND l.model=? AND l.year=? AND l.mileage=? AND ABS(l.price-?)<=500 LIMIT 1",
        (user, l["uid"], l["model"], l["year"], l["mileage"], l["price"]))
    return await cur.fetchone() is not None


async def set_feedback(user, uid, value):
    await _db.execute("INSERT INTO user_listings(user_id, uid, feedback) VALUES(?,?,?) "
                      "ON CONFLICT(user_id, uid) DO UPDATE SET feedback=excluded.feedback", (user, uid, value))
    await _db.commit()


async def labeled(user):
    cur = await _db.execute("SELECT features, feedback FROM user_listings WHERE user_id=? AND feedback IS NOT NULL "
                            "AND features IS NOT NULL AND features<>'{}'", (user,))
    return [(json.loads(r["features"]), r["feedback"]) for r in await cur.fetchall()]


async def fetchall(q, args=()):
    """Произвольный запрос на чтение (аналитика)."""
    cur = await _db.execute(q, args)
    return [dict(r) for r in await cur.fetchall()]


# ---------- гараж (сделки) ----------
DEAL_COLS = {"uid", "title", "url", "make", "model", "year", "status", "ask_price", "market", "buy_price",
             "sell_price", "costs", "notes", "bought_at", "sold_at", "remind_at", "remind_text"}


async def add_deal(user, **f):
    """Если машина уже в гараже — возвращает её id."""
    if f.get("uid"):
        cur = await _db.execute("SELECT id FROM deals WHERE user_id=? AND uid=?", (user, f["uid"]))
        r = await cur.fetchone()
        if r:
            return r["id"], False
    f = {k: v for k, v in f.items() if k in DEAL_COLS}
    now = time.time()
    cols = ["user_id", "created", "updated", *f]
    cur = await _db.execute(f"INSERT INTO deals({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                            [user, now, now, *f.values()])
    await _db.commit()
    return cur.lastrowid, True


async def get_deal(did, user):
    cur = await _db.execute("SELECT * FROM deals WHERE id=? AND user_id=?", (did, user))
    r = await cur.fetchone()
    return dict(r) if r else None


async def list_deals(user, statuses=None):
    q, args = "SELECT * FROM deals WHERE user_id=?", [user]
    if statuses:
        q += f" AND status IN ({','.join('?' * len(statuses))})"
        args += list(statuses)
    cur = await _db.execute(q + " ORDER BY updated DESC", args)
    return [dict(r) for r in await cur.fetchall()]


async def update_deal(did, user, **f):
    f = {k: v for k, v in f.items() if k in DEAL_COLS}
    f["updated"] = time.time()
    await _db.execute(f"UPDATE deals SET {','.join(k + '=?' for k in f)} WHERE id=? AND user_id=?",
                      [*f.values(), did, user])
    await _db.commit()


async def delete_deal(did, user):
    await _db.execute("DELETE FROM deals WHERE id=? AND user_id=?", (did, user))
    await _db.commit()


async def due_reminders(now):
    cur = await _db.execute("SELECT * FROM deals WHERE remind_at IS NOT NULL AND remind_at<=?", (now,))
    return [dict(r) for r in await cur.fetchall()]


async def stats(user):
    cur = await _db.execute("""SELECT COUNT(*) total,
           SUM(CASE WHEN source='olx' THEN 1 ELSE 0 END) olx,
           SUM(CASE WHEN source='otomoto' THEN 1 ELSE 0 END) otomoto FROM listings""")
    st = dict(await cur.fetchone())
    cur = await _db.execute("""SELECT SUM(sent) sent,
           SUM(CASE WHEN feedback=1 THEN 1 ELSE 0 END) likes,
           SUM(CASE WHEN feedback=0 THEN 1 ELSE 0 END) dislikes FROM user_listings WHERE user_id=?""", (user,))
    st.update(dict(await cur.fetchone()))
    return st
