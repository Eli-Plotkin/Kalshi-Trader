"""Live check: the bot's tip-off times match the NBA's official schedule.

The bot never asks the NBA for its schedule. It works out each game's tip-off from Kalshi's market
data: the market's expected expiration minus a fixed offset (EXPECTED_EXPIRATION_AFTER_TIP in
trader.engine.nba_scheduler). That offset was measured by hand once, on 30 games. This test fetches
today's real data from both sides and checks every upcoming game the bot would see against the
league's schedule, so a change on Kalshi's side shows up here before it shows up as an order
placed at the wrong time.

It also checks home and away: the bot reads the teams from Kalshi's ticker as away then home, and a
swapped pair would not be found in the league schedule.

Needs the network and runs against live data, so it is not part of `make check`. Run it with
`make live`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import requests

from trader.discovery.nba_schedule import STATS_NBA_HEADERS, STATS_SCHEDULE_URL, season_string_for_date
from trader.engine.nba_scheduler import games_from_kalshi_markets

pytestmark = pytest.mark.live

KALSHI_MARKETS_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"   # public market data
LOOKAHEAD = timedelta(days=14)
TOLERANCE = timedelta(minutes=5)      # a wrong offset is off by hours; this only absorbs rounding
MIN_MATCHED = 3


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.fixture(scope="module")
def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def bot_games(now):
    """The upcoming games exactly as the bot builds them from Kalshi's open markets."""
    markets, cursor = [], None
    for _ in range(10):
        params = {"series_ticker": "KXNBAGAME", "status": "open", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        response = requests.get(KALSHI_MARKETS_URL, params=params, timeout=20)
        response.raise_for_status()
        body = response.json()
        markets += body.get("markets", [])
        cursor = body.get("cursor")
        if not cursor:
            break
    games = games_from_kalshi_markets(markets, now=now, window_hours=LOOKAHEAD.total_seconds() / 3600)
    if not games:
        pytest.skip("no upcoming NBA games are open on Kalshi (off-season?)")
    return games


@pytest.fixture(scope="module")
def league_tip_offs(now):
    """{(away, home): [tip-off times]} from the NBA's own schedule for this season."""
    response = requests.get(STATS_SCHEDULE_URL, headers=STATS_NBA_HEADERS, timeout=30,
                            params={"LeagueID": "00", "Season": season_string_for_date(now.date())})
    response.raise_for_status()
    tips: dict[tuple[str, str], list[datetime]] = {}
    for day in response.json()["leagueSchedule"]["gameDates"]:
        for game in day["games"]:
            if game.get("gameDateTimeUTC"):
                key = (game["awayTeam"]["teamTricode"], game["homeTeam"]["teamTricode"])
                tips.setdefault(key, []).append(_utc(game["gameDateTimeUTC"]))
    assert tips, "the NBA schedule came back empty"
    return tips


def test_bot_tip_offs_match_the_league_schedule(bot_games, league_tip_offs):
    matched, problems = [], []
    for game in bot_games:
        away, home = game["awayTeam"]["teamTricode"], game["homeTeam"]["teamTricode"]
        bot_tip = _utc(game["gameTimeUTC"])
        label = f"{away} @ {home}, bot tip-off {bot_tip:%Y-%m-%d %H:%M}Z"
        candidates = league_tip_offs.get((away, home))
        if not candidates:
            problems.append(f"{label}: no such away @ home game in the NBA schedule "
                            f"(team codes or home/away differ)")
            continue
        league_tip = min(candidates, key=lambda t: abs(t - bot_tip))
        if abs(league_tip - bot_tip) > TOLERANCE:
            problems.append(f"{label}: the NBA says {league_tip:%Y-%m-%d %H:%M}Z "
                            f"(off by {abs(league_tip - bot_tip)})")
        else:
            matched.append(label)
    assert not problems, f"{len(problems)} of {len(bot_games)} games disagree:\n" + "\n".join(problems)
    assert len(matched) >= MIN_MATCHED, f"only {len(matched)} games to compare: {matched}"
    print(f"\n{len(matched)} games match the NBA schedule, e.g. " + "; ".join(matched[:3]))
