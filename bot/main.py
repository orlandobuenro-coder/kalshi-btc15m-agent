
import json
import time
import httpx
from pathlib import Path
from datetime import datetime, timezone

from .config import Config
from .client import KalshiDemoClient
from .market import discover_open_btc15m, get_orderbook, snapshot


def main():
    cfg = Config()
    cfg.validate()

    print(
        "Kalshi BTC 15m DEMO observer starting.",
        flush=True
    )
    print("Trading disabled.", flush=True)

    client = KalshiDemoClient(cfg)

    out = Path("/data/observations.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)

    poll_interval = 30
    retry_delay = 30
    max_retry_delay = 300
    consecutive_errors = 0

    print(f"Storage location: {out}", flush=True)

    while True:
        try:
            market = discover_open_btc15m(client)

            if not market:
                print(
                    "No active BTC market found.",
                    flush=True
                )
            else:
                book = get_orderbook(
                    client, market["ticker"]
                )

                row = snapshot(market, book)

                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")

                print(
                    f"Storage: {out.stat().st_size} bytes saved",
                    flush=True
                )

                print(
                    json.dumps({
                        "market": market.get("ticker"),
                        "status": market.get("status"),
                        "yes_bid": market.get("yes_bid_dollars"),
                        "yes_ask": market.get("yes_ask_dollars"),
                        "no_bid": market.get("no_bid_dollars"),
                        "no_ask": market.get("no_ask_dollars"),
                        "volume": market.get("volume_fp"),
                        "close_time": market.get("close_time")
                    }),
                    flush=True
                )

            if consecutive_errors:
                print("Connection recovered.", flush=True)

            consecutive_errors = 0
            retry_delay = 30
            time.sleep(poll_interval)

        except (httpx.RequestError, httpx.HTTPStatusError) as e:
            consecutive_errors += 1

            print(
                f"API error #{consecutive_errors}: {e}",
                flush=True
            )
            print(
                f"Retrying in {retry_delay} seconds.",
                flush=True
            )

            time.sleep(retry_delay)
            retry_delay = min(
                retry_delay * 2, max_retry_delay
            )

        except KeyboardInterrupt:
            print("Observer stopped.", flush=True)
            break

        except Exception as e:
            print(
                f"Unexpected error: {type(e).__name__}: {e}",
                flush=True
            )
            raise


if __name__ == "__main__":
    main()
