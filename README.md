# Kalshi BTC 15-minute Demo Agent (fail-closed starter)

This is a **demo-only execution scaffold**, not a profitable strategy and not a live-ready trading system.

## Safety defaults
- Uses Kalshi **demo** host only (`external-api.demo.kalshi.co`).
- Refuses to start unless `KALSHI_ENV=demo`.
- Does not contain production endpoints or a live-trading switch.
- Starts in `DRY_RUN=true`; simulated decisions are logged locally.
- Daily loss guard is $10 (configurable downward; do not raise for initial tests).
- Maximum one open order at a time, maximum 1 contract per order.
- No strategy signal is enabled by default. `SIGNAL_MODE=observe` logs market snapshots only.
- No credentials are included. Never paste API private keys into chat.

## 1. Create a Kalshi demo account and API key
1. Open https://demo.kalshi.co and create/sign in to a demo account.
2. Create a demo API key in your demo account settings.
3. Download the private PEM key and store it outside this project, e.g. `~/.kalshi/demo-private-key.pem`.
4. Keep demo credentials separate from production credentials.

## 2. Install
Python 3.11+ recommended.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\\Scripts\\Activate.ps1
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env   # Windows
# cp .env.example .env   # macOS/Linux
```

Edit `.env` with the demo API key ID and private key path. Do not put the PEM contents in `.env`.

## 3. Run safely
```bash
python -m bot.main
```

It will:
- verify the environment is demo,
- read the public BTC 15-minute series metadata,
- list open markets in that series,
- fetch the order book for the nearest open market,
- print a market snapshot,
- write JSONL observations to `data/observations.jsonl`.

It does **not** submit orders in this starter.

## 4. What must be completed before demo order automation
This scaffold deliberately leaves execution disabled. Before enabling even demo orders, validate against current official API docs:
- exact series/market ticker mapping for the current KXBTC15M contract,
- market rules and settlement reference for every contract,
- signed V2 order schema and price units,
- order/fill reconciliation and cancel-on-disconnect behavior,
- daily realized + unrealized loss calculation from authoritative account data,
- idempotent client order IDs and duplicate prevention,
- clock synchronization, rate limits, reconnects, and alerting.

A production-grade autonomous bot must also have persistent storage, monitoring, a kill switch, and independent reconciliation. Do not treat this starter as production-ready.

## 5. Demo API hosts
REST: `https://external-api.demo.kalshi.co/trade-api/v2`

The production host is intentionally not configured anywhere in this project.

## Notes
Kalshi's demo account and API credentials are separate from production. Demo behavior/prices may differ from production. The agent is intentionally observation-only until the execution and risk controls have been independently tested.
