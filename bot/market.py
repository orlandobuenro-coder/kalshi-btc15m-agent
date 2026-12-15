
from datetime import datetime, timezone

SERIES_TICKER = "KXBTC15M"


def parse_time(value):
    if not value:
        return None

    try:
        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
        if dt.tzinfo is None:
            return None
        return dt
    except (ValueError, TypeError, AttributeError):
        return None


def discover_open_btc15m(client):
    now = datetime.now(timezone.utc)

    data = client.get(
        "/markets",
        params={
            "series_ticker": SERIES_TICKER,
            "status": "open",
            "limit": 100
        }
    )

    markets = data.get("markets", [])
    valid_markets = []

    for market in markets:
        status = str(market.get("status", "")).lower()
        ticker = market.get("ticker") or ""

        open_time = parse_time(market.get("open_time"))
        close_time = parse_time(market.get("close_time"))

        if status not in ("open", "active"):
            continue

        if not ticker.startswith(SERIES_TICKER + "-"):
            continue

        if not open_time or not close_time:
            continue

        if not open_time <= now < close_time:
            continue

        valid_markets.append((close_time, market))

    if not valid_markets:
        print(
            "No active BTC 15-minute demo markets found.",
            flush=True
        )
        return None

    valid_markets.sort(key=lambda item: item[0])

    return valid_markets[0][1]


def get_orderbook(client, ticker):
    return client.get(f"/markets/{ticker}/orderbook")



def snapshot(market, orderbook):
    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "series_ticker": SERIES_TICKER,
        "market_ticker": market.get("ticker"),
        "status": market.get("status"),
        "open_time": market.get("open_time"),
        "close_time": market.get("close_time"),
        "yes_bid_dollars": market.get("yes_bid_dollars"),
        "yes_ask_dollars": market.get("yes_ask_dollars"),
        "no_bid_dollars": market.get("no_bid_dollars"),
        "no_ask_dollars": market.get("no_ask_dollars"),
        "last_price_dollars": market.get("last_price_dollars"),
        "volume_fp": market.get("volume_fp"),
        "raw_market": market,
        "orderbook": orderbook,
    }

