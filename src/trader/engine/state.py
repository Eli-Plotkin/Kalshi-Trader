"""The running bot's shared state: its settings, ledger, scheduler, remote-pause poller and trade lock.

Set once at startup by trader.engine.runner (settings, ledger, mode) and by the run loop (scheduler); every
job reads them from here. None means "not running" (unit tests, ad-hoc use).
"""
import threading


# The bot's settings (trader.engine.settings.Settings), loaded once at startup and set by
# runner.run_bot(); every job reads them from here.
SETTINGS = None
# Set by runner.run_bot(); None means "don't record" (unit tests, ad-hoc use).
LEDGER = None
# The running scheduler, set by runner._run_loop(). Jobs that need to queue follow-up jobs (the health
# job resolving a lost order) use this; None means no scheduler is available.
SCHEDULER = None
# The remote-pause poller (trader.ledger.control), set by runner._run_locked() when a replication store is
# configured; None means remote pause is unavailable (the local STOP_TRADING file still works).
CONTROL_POLLER = None
# True when a control store IS configured but the poller could not be built (bad credentials...):
# a LIVE bot treats that like an unverified channel and refuses orders.
CONTROL_BUILD_FAILED = False
# Set by runner._run_locked(). Dry runs are never blocked by the "remote_unverified" rule.
DRY_RUN = True


# One evaluation at a time. Everything from reading cash/positions through placing the order
# and recording the position is a check-then-act sequence on shared money: without this, two
# games tipping together each see the same cash and the same open exposure, and together can
# exceed the exposure cap (or spend cash twice).
TRADE_LOCK = threading.Lock()
