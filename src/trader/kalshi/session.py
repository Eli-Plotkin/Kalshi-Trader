"""Shared plumbing for the Kalshi client: request signing, the HTTP session and its GET-only
retries, signed-GET and pagination helpers, and the clock-skew estimate. Credentials arrive as
constructor arguments; nothing here reads the environment."""
import time
from email.utils import parsedate_to_datetime
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import base64
from urllib.parse import urlparse
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.backends import default_backend

MAX_RETRY_AFTER_SECONDS = 10
MAX_SKEW_ROUND_TRIP_SECONDS = 5.0
SKEW_SAMPLES = 3


def estimate_clock_skew(session, url, timeout=5, now=time.time,
                        samples=SKEW_SAMPLES, max_round_trip=MAX_SKEW_ROUND_TRIP_SECONDS):
    """Estimate local clock skew (seconds) from an HTTP `Date` response header.

    Returns local - server: positive means the local clock is AHEAD. Any response
    carries a Date header (even an error status), so the status is not checked.
    The header has 1-second resolution, so the server time is taken as the middle
    of that second, and local time as the midpoint of the request round trip.

    The midpoint is only as good as the round trip is short: a request that took 60s
    (laptop slept mid-request, network stall) leaves the midpoint ~30s off. So, as NTP
    does, take up to `samples` readings, keep the one with the SHORTEST round trip, and
    raise if even that exceeds `max_round_trip` rather than report a bogus number.
    Accuracy is about +-1s for a normal round trip. Raises on network errors, a
    missing/unparseable Date header, or no trustworthy sample; `session` and `now` are
    injectable for tests.
    """
    best = None                      # (round_trip, skew)
    for _ in range(max(1, samples)):
        sent = now()
        resp = session.get(url, timeout=timeout)
        received = now()
        date_header = resp.headers.get("Date")
        if not date_header:
            raise ValueError("response has no Date header")
        server = parsedate_to_datetime(date_header).timestamp() + 0.5
        round_trip = received - sent
        skew = (sent + received) / 2.0 - server
        if best is None or round_trip < best[0]:
            best = (round_trip, skew)
        if round_trip <= max_round_trip:
            break                    # a fast sample is trustworthy; no need for more
    if best[0] > max_round_trip:
        raise ValueError(f"clock-skew measurement unreliable: best round trip took "
                         f"{best[0]:.1f}s (limit {max_round_trip:.0f}s); machine asleep or network stalled?")
    return best[1]


# Hard cap on pages followed per call. 50 pages x 1000 rows is far beyond anything this
# bot produces; hitting it raises (a silently truncated list could fake a "not found").
MAX_PAGES = 50
PAGE_LIMIT = 1000


class KalshiSession:
    """Signing, the HTTP session (GET retries) and signed-GET plumbing shared by reads and trades."""

    def __init__(self, base_url, key_id, key_file_path, timeout=10):
        self.base_url = base_url.rstrip('/') 
        self.timeout = timeout
        self.key_id = key_id
        self.session = requests.Session()
        # Retry READS only on rate-limit / transient server errors (honours
        # Retry-After). POST is never retried here: a retried order could double-buy;
        # order safety is handled by client_order_id + reconciliation instead.
        retry_kwargs = dict(total=3, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504),
                            allowed_methods=frozenset({"GET"}), respect_retry_after_header=True)
        try:
            # urllib3 defaults to honouring a Retry-After of up to 6 HOURS. A request that sleeps that
            # long while the bot holds its trade lock would stall every game, so cap it.
            retry = Retry(retry_after_max=MAX_RETRY_AFTER_SECONDS, **retry_kwargs)
        except TypeError:                 # older urllib3 without the parameter
            retry_kwargs["respect_retry_after_header"] = False
            retry = Retry(**retry_kwargs)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))
        
        # Load the RSA Private Key
        with open(key_file_path, "rb") as key_file:
            self.private_key = serialization.load_pem_private_key(
                key_file.read(),
                password=None,
                backend=default_backend()
            )

    def clock_skew_seconds(self):
        """Local clock minus Kalshi's (seconds), via a cheap unauthenticated GET."""
        return estimate_clock_skew(self.session, f"{self.base_url}/exchange/status",
                                   timeout=self.timeout)

    def _sign_request(self, method, endpoint_path):
        """
        method: GET, POST, DELETE
        endpoint_path: The relative path starting with / (e.g., "/markets")
        """
        # 1. Parse the base URL to get the V2 prefix (e.g., "/trade-api/v2")
        parsed_base = urlparse(self.base_url)
        base_path = parsed_base.path 
        
        # 2. Combine to get the full path for the signature
        # Result: "/trade-api/v2/markets"
        full_relative_path = base_path + endpoint_path

        timestamp = str(int(time.time() * 1000))
        
        # 3. Create the Signature Message
        msg = f"{timestamp}{method}{full_relative_path}"
        
        signature = self.private_key.sign(
            msg.encode('utf-8'),
            asym_padding.PSS(mgf=asym_padding.MGF1(hashes.SHA256()), salt_length=asym_padding.PSS.DIGEST_LENGTH),
            hashes.SHA256()
        )
        
        return {
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode('utf-8'),
            "KALSHI-ACCESS-TIMESTAMP": timestamp,
            "Content-Type": "application/json"
        }

    def _get_json(self, path, params=None, not_found_ok=False):
        """Signed GET. The signature covers `path` only (no query string). Raises on
        errors; returns None on HTTP 404 only when `not_found_ok`."""
        headers = self._sign_request("GET", path)
        kwargs = {"params": params} if params else {}
        resp = self.session.get(f"{self.base_url}{path}", headers=headers,
                                timeout=self.timeout, **kwargs)
        if not_found_ok and resp.status_code == 404:
            return None
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict):
            raise ValueError(f"GET {path}: expected a JSON object, got {type(body).__name__}")
        return body

    def _get_paginated(self, path, key, params=None, max_pages=None):
        """Follow `cursor` until exhausted; returns the concatenated `key` rows (dicts only).
        Raises if more than `max_pages` pages are needed or the cursor repeats."""
        max_pages = max_pages or MAX_PAGES
        params = dict(params or {})
        params.setdefault("limit", PAGE_LIMIT)
        rows, seen = [], set()
        for _ in range(max_pages):
            body = self._get_json(path, params)
            rows.extend(r for r in (body.get(key) or []) if isinstance(r, dict))
            cursor = body.get("cursor") or None
            if not cursor:
                return rows
            if cursor in seen:
                raise RuntimeError(f"GET {path}: pagination cursor repeated ({cursor!r})")
            seen.add(cursor)
            params["cursor"] = cursor
        raise RuntimeError(f"GET {path}: more than {max_pages} pages; refusing to return a truncated list")
