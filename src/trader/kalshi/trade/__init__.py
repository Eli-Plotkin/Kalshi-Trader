"""Order placement and cancellation. Only the engine may import this."""
import logging
import uuid

import requests

from trader.kalshi.read import KalshiReader


class KalshiClient(KalshiReader):
    """The full client: every read, plus order placement and cancellation."""

    @staticmethod
    def _to_v2_leg(action, side, price_cents):
        """Map (buy/sell, yes/no, price) onto V2's single YES-leg book.

        V2 only speaks bid/ask on the YES leg. Buying NO at p is an ask on YES
        at 100-p; selling NO at p is a bid on YES at 100-p.
        """
        if side == "yes":
            return ("bid" if action == "buy" else "ask"), price_cents
        return ("ask" if action == "buy" else "bid"), 100 - price_cents

    def place_limit_order(
        self,
        ticker,
        count,
        price,
        action="buy",
        side="yes",
        expiration_ts=None,
        client_order_id=None,
    ):
        """Place a limit order via the V2 endpoint (POST /portfolio/events/orders).

        `price` is in cents for the contract named by `side`. Returns the V2
        response dict (order_id, fill_count, remaining_count, ...) on success,
        "INSUFFICIENT_FUNDS" if rejected for balance, "LOCATION_ATTESTATION" if Kalshi
        requires the user to re-verify location (HTTP 403), "DUPLICATE_ORDER" if
        Kalshi already has an order with this client_order_id (HTTP 409), or
        None on any other failure.
        """
        path = "/portfolio/events/orders"
        client_order_id = client_order_id or str(uuid.uuid4())
        v2_side, yes_cents = self._to_v2_leg(action, side, int(price))

        payload = {
            "ticker": ticker,
            "side": v2_side,
            "count": str(int(count)),
            "price": f"{yes_cents / 100:.4f}",
            "time_in_force": "good_till_canceled",
            "self_trade_prevention_type": "taker_at_cross",
            "client_order_id": client_order_id,
        }
        # expiration_time: unix seconds; only valid with good_till_canceled.
        if expiration_ts is not None:
            payload["expiration_time"] = int(expiration_ts)

        headers = self._sign_request("POST", path)

        try:
            resp = self.session.post(f"{self.base_url}{path}", json=payload, headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()

        except requests.exceptions.HTTPError as e:
            if resp.status_code == 409:
                logging.warning(
                    f"DUPLICATE ORDER: client_order_id {client_order_id} already exists"
                )
                return "DUPLICATE_ORDER"

            error_msg = resp.text.lower()
            if resp.status_code == 403 and "location_attestation" in error_msg.replace(" ", "_"):
                logging.critical(
                    "ORDER REJECTED: Kalshi location attestation missing/expired -- "
                    "re-verify location in the Kalshi app or website. No orders will go through."
                )
                return "LOCATION_ATTESTATION"
            if "insufficient" in error_msg or "balance" in error_msg:
                logging.warning("ORDER REJECTED: INSUFFICIENT FUNDS")
                return "INSUFFICIENT_FUNDS"

            logging.error(f"Order Failed: {e}")
            logging.error(f"Server Response: {resp.text}")
            return None

        except Exception as e:
            logging.error(f"Connection Error: {e}")
            return None

    def cancel_order(self, order_id, market_ticker=None):
        """Cancel via V2 (DELETE /portfolio/events/orders/{order_id}).

        `market_ticker` lets Kalshi auto-route to the right shard.
        """
        path = f"/portfolio/events/orders/{order_id}"
        headers = self._sign_request("DELETE", path)
        kwargs = {"params": {"market_ticker": market_ticker}} if market_ticker else {}
        try:
            resp = self.session.delete(f"{self.base_url}{path}", headers=headers, **kwargs, timeout=self.timeout)
            
            # If it's 404, the order is already gone (filled or cancelled).
            # This is NOT a crash-worthy error.
            if resp.status_code == 404:
                return False 
                
            resp.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            # If it's a 400 (e.g. "Cannot cancel filled order"), we also return False
            # so the main logic proceeds to check the status.
            return False
        except Exception:
            return False
