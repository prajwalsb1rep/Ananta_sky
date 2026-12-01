# Ananta Sky · Prajwal Labs

**You pick the date. We hunt the fare.**

Personal, single-operator, fixed-date airfare hunting MVP. One-way Indian domestic economy fares in INR; optional non-stop filter and target budget. It records observations, evaluates buying opportunities and queues Telegram notifications. No booking or payment automation.

## Security: immediate action required
Rotate the previously exposed Neon and Amadeus credentials. This branch removes the legacy executable scripts containing secrets, but main and prior Git history still contain them. Rotation is essential. Never put real keys, chat IDs, database files or private observations into Git. No old database is contacted.

## Cloud pilot (Neon PostgreSQL)

See [live pilot runbook](docs/live-setup.md). The new cloud worker supports a persistent PostgreSQL database, durable quota reservations, an advisory lock, a freshness-aware notification outbox and optional historical model reference. SQLite remains the isolated local demo. Live scheduler is disabled by default; do not enable before configuring credentials and verifying provider terms.

## Local setup
Requires Python 3.11+. No packages needed for the runtime.

    python -m ananta --demo init
    python -m ananta --demo add BLR DEL 2027-01-23 --nonstop --target 4500
    python -m ananta --demo list
    python -m ananta --demo tick
    python -m ananta --demo list

Choose a future departure date when running. Demo checks use explicitly synthetic prices, separate database storage and no real Telegram messages. Use ANANTA_DB to choose your private live database.

For live use, set environment variables (see .env.example). Create a Telegram bot via BotFather, start a private chat with it, and obtain your own chat ID via the Bot API. Configure the SerpApi key after verifying account quota and data retention terms. Set ANANTA_MONTHLY_LIMIT to a conservative share of your actual allowance; default 200 attempts per UTC month, maximum 250, no automatic overage. The local counter does not know about other apps using the same API account.

    python -m ananta tick
    python -m ananta list
    python -m ananta booked 1

The tick command reserves quota before requests, checks at most five due hunts per invocation, stores observations, and retries pending alerts. Run it on a private machine with an OS scheduler, approximately hourly; searches themselves are spaced by 24 hours (with a final check eligible on the deadline day). Do not run overlapping ticks. SQLite is persistent only on the machine where it runs. A hosted scheduler, durable cloud database, user authentication, web app and secure per-user Telegram linking are not yet implemented. No scheduled job has been activated by this commit. Avoid putting credentials into shell history. Telegram links open a route/date search, not a reserved or guaranteed ticket.

## Models
    python -m pip install -r requirements.txt
    python -m ananta.train_fair --csv Clean_Dataset.csv --out models/fair.cbm

The optional CatBoost model estimates comparable historical economy fares (route, airline, departure time, stops and lead time). Reports holdout MAE versus a median-price baseline using grouped flight/route splits. This is an offline diagnostic, not a calibrated forward-price forecast. It is deliberately NOT used to issue live buying alerts until validated against fresh prices. No training result or model file is claimed here. Dataset provenance, licensing, age and schema must be checked before deployment.

Future price-drop and quantile models need repeated comparable search snapshots across fixed departure dates, time-based holdouts and policy backtests. Until then the transparent policy alerts on target hits, meaningful observed new lows, or the booking deadline. It does not assert an absolute future minimum or use invented probabilities.

## Tests
    python -m unittest discover -s tests -v

See docs/product.md for scope, acceptance tests and the next milestones.
