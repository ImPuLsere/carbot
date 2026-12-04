r"""Отчёт по базе бота: пользователи, их поиски и журнал запросов.

Запуск:  .venv\Scripts\python.exe -X utf8 db_report.py          — всё
         .venv\Scripts\python.exe -X utf8 db_report.py log 50   — последние 50 записей журнала
Или просто попроси Claude: «покажи базу пользователей».
База: data/carbot.db (SQLite). Удобные представления: v_users, v_searches, v_search_log.
"""
import json
import sqlite3
import sys

from config import DB_PATH

KIND_RU = {"saved": "💾 сохранил", "voice": "🎙 голосом", "text": "⌨️ текстом", "paused": "⏸ пауза",
           "resumed": "▶️ включил", "deleted": "🗑 удалил"}


def params_short(p):
    if not p:
        return ""
    p = json.loads(p)
    parts = [p.get("make_name") or p.get("make"), p.get("model_name") or p.get("model"), p.get("engine_label")]
    if p.get("year_from") or p.get("year_to"):
        parts.append(f"{p.get('year_from') or '…'}–{p.get('year_to') or '…'}")
    if p.get("price_to"):
        parts.append(f"до {p['price_to'] // 1000}k zł")
    if p.get("mileage_to"):
        parts.append(f"до {p['mileage_to'] // 1000}k km")
    return " · ".join(str(x) for x in parts if x)


def main():
    c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    if what in ("all", "users"):
        print("=== ПОЛЬЗОВАТЕЛИ ===")
        for u in c.execute("SELECT * FROM v_users ORDER BY joined"):
            print(f"• {u['name']} (@{u['username'] or '—'}, id {u['id']}) с {u['joined']} — активных поисков "
                  f"{u['active_searches']}, запросов {u['log_entries']}, предложений {u['offers_sent']}, в гараже {u['garage']}")
    if what in ("all", "searches"):
        print("\n=== ПОИСКИ ===")
        for s in c.execute("SELECT * FROM v_searches ORDER BY user_id, id"):
            st = "🟢" if s["active"] else "⏸"
            print(f"{st} #{s['id']} {s['user_name']}: {s['name']} | {params_short(s['params'])} | "
                  f"создан {s['created']}, проверка {s['last_run'] or '—'}")
    if what in ("all", "log"):
        print(f"\n=== ЖУРНАЛ (последние {limit}) ===")
        rows = list(c.execute("SELECT * FROM v_search_log ORDER BY id DESC LIMIT ?", (limit,)))
        for r in reversed(rows):
            res = f" → найдено {r['found']}, показано {r['sent']}" if r["found"] is not None else ""
            print(f"{r['time']} {r['user_name']}: {KIND_RU.get(r['kind'], r['kind'])} «{r['text'] or ''}»"
                  f"{' | ' + params_short(r['params']) if r['params'] else ''}{res}")


if __name__ == "__main__":
    main()
