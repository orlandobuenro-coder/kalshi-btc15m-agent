from datetime import datetime, timezone

SERIES_TICKER = "KXBTC15M"

def discover_open_btc15m(client):
    # Public market discovery. The series ticker is not assumed to be the
    # current individual market ticker; we resolve active markets each run.
    data = client.get("/markets", params={"series_ticker": SERIES_TICKER, "status": "open", "limit": 100})
    markets = data.get("markets", [])
    if not markets:
        return None
    now = datetime.now(timezone.utc)
    def start_key(m):
        # Prefer markets with a parseable close time still ahead.
        close = m.get("close_time") or m.get("expiration_time")
        if not close:
            return "9999"
        return close
    markets.sort(key=start_key)
    return markets[0]

def get_orderbook(client, ticker):
    return client.get(f"/markets/{ticker}/orderbook")

def snapshot(market, orderbook):
    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "series_ticker": SERIES_TICKER,
        "market_ticker": market.get("ticker"),
        "title": market.get("title"),
        "status": market.get("status"),
        "open_time": market.get("open_time"),
        "close_time": market.get("close_time"),
        "expiration_time": market.get("expiration_time"),
        "yes_bid": market.get("yes_bid"),
        "yes_ask": market.get("yes_ask"),
        "no_bid": market.get("no_bid"),
        "no_ask": market.get("no_ask"),
        "last_price": market.get("last_price"),
        "volume": market.get("volume"),
        "orderbook": orderbook,
    }
