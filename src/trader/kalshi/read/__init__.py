"""Read-only Kalshi endpoints: markets, orderbooks, fills, settlements, positions, balance."""
import logging

from trader.kalshi.convert import (normalize_fill, normalize_order, normalize_position,
                                   normalize_settlement, _unix_ts)
from trader.kalshi.session import KalshiSession

ORDER_STATUSES = ("resting", "executed", "canceled")


class KalshiReader(KalshiSession):
    """Read-only endpoints. GET only; nothing here can place, amend or cancel an order."""

    def fetch_nba_markets(self, raise_on_error=False):
        """Fetches active NBA Game Winner markets.

        Errors are swallowed to [] by default; pass raise_on_error=True when an empty
        list must be distinguishable from a failed fetch (e.g. building the schedule).
        """
        path = "/markets"
        
        # CORRECT: Pass only "/markets" to the signer
        headers = self._sign_request("GET", path)
        
        # Kalshi V2 Filter: "series_ticker" is the most efficient way
        params = {"limit": 100, "status": "open", "series_ticker": "KXNBAGAME"}
        
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, params=params, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json().get("markets", [])
        except Exception as e:
            logging.error(f"Error fetching markets: {e}")
            if raise_on_error:
                raise
            return []

    def list_markets(self, status="open", limit=200, cursor=None, **extra_params):
        """Generic paginated market list. Returns (markets, next_cursor)."""
        path = "/markets"
        headers = self._sign_request("GET", path)
        params = {"limit": limit, "status": status, **extra_params}
        if cursor:
            params["cursor"] = cursor
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, params=params, timeout=self.timeout)
            resp.raise_for_status()
            body = resp.json()
            return body.get("markets", []), body.get("cursor") or None
        except Exception as e:
            logging.error(f"list_markets failed: {e}")
            return [], None

    def get_balance(self):
        """Returns available cash in cents, or None on error."""
        path = "/portfolio/balance"
        headers = self._sign_request("GET", path)
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json().get("balance")
        except Exception as e:
            logging.error(f"get_balance failed: {e}")
            return None

    def list_positions(self, raise_on_error=False):
        """Returns list of current market positions.

        By default errors are swallowed and an empty list returned, which is
        indistinguishable from "no positions". Callers that act on emptiness
        (e.g. clearing local state) must pass raise_on_error=True.
        """
        path = "/portfolio/positions"
        headers = self._sign_request("GET", path)
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json().get("market_positions", [])
        except Exception as e:
            logging.error(f"list_positions failed: {e}")
            if raise_on_error:
                raise
            return []

    def get_market(self, ticker):
        """Single-market fetch. Returns the market dict (with prices, status,
        result on settled markets) or None on error."""
        path = f"/markets/{ticker}"
        headers = self._sign_request("GET", path)
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json().get("market")
        except Exception as e:
            logging.error(f"get_market({ticker}) failed: {e}")
            return None

    def get_orderbook(self, ticker):
        """Gets the orderbook to calculate the spread."""
        path = f"/markets/{ticker}/orderbook"
        
        # CORRECT: Pass only the relative path
        headers = self._sign_request("GET", path)
        
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, timeout=self.timeout)
            # Orderbooks for new markets might be empty, so handle 404 gracefully
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json().get("orderbook_fp", {})
        except Exception as e:
            return None

    def get_order_status(self, order_id):
        path = f"/portfolio/orders/{order_id}"
        headers = self._sign_request("GET", path)
        try:
            resp = self.session.get(f"{self.base_url}{path}", headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json().get("order", {})
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Read-only reconciliation endpoints (docs/design-g4-reconciliation.md s4).
    # These RAISE on any network / HTTP error: None / [] mean a CONFIRMED
    # not-found / empty, never "could not ask". GET only; nothing here can
    # place, amend or cancel an order.
    # ------------------------------------------------------------------

    def get_order(self, order_id):
        """GET /portfolio/orders/{order_id} -> normalized order dict, or None on HTTP 404."""
        body = self._get_json(f"/portfolio/orders/{order_id}", not_found_ok=True)
        if body is None:
            return None
        order = body.get("order")
        if not isinstance(order, dict) or not order:
            return None
        return normalize_order(order)

    def get_order_by_client_id(self, client_order_id, ticker=None, include_historical=True):
        """Find an order by our client_order_id. Returns the normalized order or None.

        The orders endpoint has NO client_order_id filter, so list orders (filtered by
        `ticker` when given, once per status: resting/executed/canceled), following
        pagination, and match locally; if still unmatched and `include_historical`,
        also scan GET /historical/orders. None is returned only after every listing
        completed without error; any failure raises so a lookup problem is never
        mistaken for "the order does not exist".
        """
        if not client_order_id:
            raise ValueError("client_order_id is required")
        base = {"ticker": ticker} if ticker else {}
        scans = [("/portfolio/orders", {**base, "status": s}) for s in ORDER_STATUSES]
        if include_historical:
            scans.append(("/historical/orders", dict(base)))
        for path, params in scans:
            for o in self._get_paginated(path, "orders", params):
                if o.get("client_order_id") == client_order_id:
                    return normalize_order(o)
        return None

    def list_fills(self, ticker=None, order_id=None, min_ts=None):
        """GET /portfolio/fills (paginated) -> list of normalized fills."""
        params = {}
        if ticker:
            params["ticker"] = ticker
        if order_id:
            params["order_id"] = order_id
        if min_ts is not None:
            params["min_ts"] = _unix_ts(min_ts)
        return [normalize_fill(f) for f in self._get_paginated("/portfolio/fills", "fills", params)]

    def list_positions_detailed(self, count_filter="position"):
        """GET /portfolio/positions (paginated) -> normalized market positions.

        `count_filter="position"` asks Kalshi for markets with a non-zero position only;
        pass None to omit the filter."""
        params = {"count_filter": count_filter} if count_filter else {}
        rows = self._get_paginated("/portfolio/positions", "market_positions", params)
        return [normalize_position(p) for p in rows]

    def list_settlements(self, min_ts=None):
        """GET /portfolio/settlements (paginated) -> normalized settlement records."""
        params = {"min_ts": _unix_ts(min_ts)} if min_ts is not None else {}
        return [normalize_settlement(s)
                for s in self._get_paginated("/portfolio/settlements", "settlements", params)]
