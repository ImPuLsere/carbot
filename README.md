# Carbot: used-car deal finder for the Polish market

A Telegram bot that watches **OLX.pl** and **Otomoto.pl** for used-car listings, filters out bad cars, scores each listing 1–100 against the market and tells a car reseller what to offer the seller and what margin to expect.

Built and used in real reselling work. Current version: **4.4** (see [CHANGELOG.md](CHANGELOG.md)).

> Русская инструкция по запуску: [README.ru.md](README.ru.md)

## What it does

- **Search wizard**: make → model → generation → engine → years, budget, mileage, gearbox, seller type. Before you choose an engine, the bot analyses the market and rates each one on liquidity, margin potential and reliability.
- **Voice and free-text search**: "skoda octavia diesel 2015-2018 up to 40k automatic". Voice messages are transcribed locally with faster-whisper; the text is parsed into search parameters with fuzzy matching against the Otomoto catalogue.
- **Monitoring**: every N minutes the bot checks all active searches (OLX first, then Otomoto) and sends only new listings that score 50 or more.
- **Hard filters on Polish listing text**: UK imports, right-hand drive, damaged / after accident / not running, no Polish registration, wrong seller type. Negations such as "nie był po wypadku" are handled.
- **Defect detection**: about 30 kinds of problems the seller mentions (turbo, gearbox, rust, Check Engine…) with a severity colour based on rough repair cost in Poland.
- **Scoring**: price vs. comparable listings, liquidity, quality, then a suggested offer (−20…−30%) and expected margin.
- **Learns your taste**: after 15 👍/👎 votes, a small logistic regression (no ML libraries) re-ranks listings per user.
- **Optional AI review**: Claude reads the descriptions of the top candidates only, to keep token cost low, with a hard usage limit.
- **Garage (deal tracking)**: statuses from "favourite" to "sold", purchase price, expenses, profit, reminders, side-by-side comparison, monthly report, and a ready-to-post Polish sale ad.
- **Market analytics**: hot models, weekly price trends, prices by year, and a ranking of dealer sellers.
- **Multi-user**: each user has their own searches, settings and learning; the owner sees who uses the bot.

## Tech stack

Python 3.12 · aiogram 3 (async Telegram bot framework) · SQLite via aiosqlite · curl_cffi (HTTP with retries and backoff) · faster-whisper (local speech-to-text) · Anthropic API (optional)

## Architecture

```
main.py          entry point
bot.py           Telegram handlers, search wizard, menus
monitor.py       market analysis and periodic search checks
scrapers/        OLX API client, Otomoto parser (__NEXT_DATA__ JSON)
http_client.py   shared HTTP client: retries, backoff, temporary host blacklisting
filters.py       hard filters on Polish listing text
defects.py       defect detection with severity
scoring.py       1–100 scores, offer price and margin
learner.py       per-user logistic regression on 👍/👎
query_parser.py  free-text / voice query → search parameters
voice.py         local speech recognition
ai.py            optional Claude review with usage limit
garage.py        deal tracking and reports
analytics.py     market analytics
db.py            SQLite schema, migrations, queries
```

## Run it

1. Create a bot with @BotFather in Telegram and copy the token.
2. Copy `.env.example` to `.env` and set `BOT_TOKEN`.
3. Install and start:

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -X utf8 main.py
```

On Windows you can double-click `start.bat` instead: it restarts the bot automatically if it crashes.

## Note

This is a personal tool. It reads public listing pages at a low request rate; check each site's terms before you use it at scale.
