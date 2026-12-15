import json
import time
from pathlib import Path

from .config import Config
from .client import KalshiDemoClient
from .market import discover_open_btc15m, get_orderbook, snapshot

def main():
    cfg = Config()
    cfg.validate()
    print("Kalshi BTC 15m DEMO observer starting — no orders can be placed.")
    client = KalshiDemoClient(cfg)

    # Public market data can be queried without credentials. If credentials
    # are configured, additionally verify access to the demo portfolio.
    if cfg.api_key_id and cfg.private_key_path:
        balance = client.get("/portfolio/balance", authenticated=True)
        print("Demo portfolio endpoint reachable.")
        print(json.dumps(balance, indent=2)[:1200])
    else:
        print("No API credentials configured; using public market data only.")

    out = Path("/data/observations.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)

    while True:
        market = discover_open_btc15m(client)
        if not market:
            print("No open KXBTC15M market found right now.")
        else:
            book = get_orderbook(client, market["ticker"])
            row = snapshot(market, book)
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            print(f"Storage: {out.stat().st_size} bytes saved to {out}", flush=True)
            print(json.dumps({k:v for k,v in row.items() if k != "orderbook"}, indent=2))
        time.sleep(30)

if __name__ == "__main__":
    main()
