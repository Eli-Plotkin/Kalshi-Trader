"""Tests for trader.discovery.nba_schedule, the one place the research scripts fetch NBA schedules."""

from __future__ import annotations

from datetime import date

import pytest

from trader.discovery import get_nba_volatility_data, nba_schedule
from trader.discovery.nba_schedule import (
    ARCHIVED_SCHEDULE_URL_TEMPLATE,
    CURRENT_SCHEDULE_URL,
    STATS_SCHEDULE_URL,
    extract_normalized_season,
    get_multiseason_schedules,
    infer_required_seasons,
    normalize_season_string,
    season_string_for_date,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class FakeSession:
    """Answers schedule URLs from a dict; anything else is a 404. Records every URL asked for."""

    def __init__(self, by_url, stats=None):
        self.by_url = by_url
        self.stats = stats or {}
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(url)
        if url == STATS_SCHEDULE_URL:
            season = params["Season"]
            if season in self.stats:
                return FakeResponse({"leagueSchedule": self.stats[season]})
            return FakeResponse({}, status_code=500)
        if url in self.by_url:
            return FakeResponse({"leagueSchedule": self.by_url[url]})
        return FakeResponse({}, status_code=404)


def league(season, tag="cdn"):
    return {"seasonYear": season, "gameDates": [], "tag": tag}


@pytest.fixture
def fake(monkeypatch):
    def install(by_url, stats=None):
        session = FakeSession(by_url, stats)
        monkeypatch.setattr(nba_schedule, "get_session", lambda: session)
        return session
    return install


def test_season_strings():
    assert season_string_for_date(date(2025, 10, 22)) == "2025-26"
    assert season_string_for_date(date(2026, 4, 1)) == "2025-26"
    assert normalize_season_string("2025-2026") == "2025-26"
    assert normalize_season_string(" 2024-25 ") == "2024-25"
    assert normalize_season_string("25-26") is None
    assert normalize_season_string("") is None
    assert normalize_season_string(None) is None
    assert extract_normalized_season({"season": "2023-2024"}) == "2023-24"
    assert extract_normalized_season(None) is None


def test_required_seasons_come_from_the_event_tickers():
    markets = [
        {"event_ticker": "KXNBAGAME-25OCT22LALGSW"},
        {"event_ticker": "KXNBAGAME-26APR01BOSNYK"},
        {"event_ticker": "KXNBAGAME-25MAR01BOSNYK"},
        {"event_ticker": "KXNFLGAME-25SEP07KCBUF"},
        {"event_ticker": None},
    ]
    assert infer_required_seasons(markets) == {"2025-26", "2024-25"}


def test_nothing_required_fetches_nothing(fake):
    session = fake({})
    assert get_multiseason_schedules(set()) == {}
    assert session.calls == []


def test_current_season_comes_from_the_current_file(fake):
    session = fake({CURRENT_SCHEDULE_URL: league("2025-26")})
    got = get_multiseason_schedules({"2025-26"})
    assert got == {"2025-26": league("2025-26")}
    assert session.calls[0] == CURRENT_SCHEDULE_URL


def test_older_seasons_are_found_in_the_archives(fake):
    fake({
        CURRENT_SCHEDULE_URL: league("2025-26"),
        ARCHIVED_SCHEDULE_URL_TEMPLATE.format(index=1): league("2024-25"),
        ARCHIVED_SCHEDULE_URL_TEMPLATE.format(index=6): league("2022-23"),
    })
    got = get_multiseason_schedules({"2024-25", "2022-23"})
    assert got == {"2024-25": league("2024-25"), "2022-23": league("2022-23")}


def test_the_archive_search_stops_after_batches_without_a_hit(fake):
    session = fake({CURRENT_SCHEDULE_URL: league("2025-26")})
    assert get_multiseason_schedules({"1999-00"}) == {}
    archive_calls = [u for u in session.calls if "scheduleLeagueV2_" in u]
    batches = nba_schedule.MAX_SCHEDULE_ARCHIVE_BATCHES_WITHOUT_HIT
    assert len(archive_calls) == batches * nba_schedule.MAX_SCHEDULE_FETCH_WORKERS


def test_stats_api_replaces_the_cdn_schedule_for_its_season(fake):
    fake({CURRENT_SCHEDULE_URL: league("2025-26")}, stats={"2025-26": league("2025-26", "stats")})
    got = get_multiseason_schedules({"2025-26"})
    assert got["2025-26"]["tag"] == "stats"


def test_volatility_script_fetches_the_seasons_its_markets_need(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    markets = [{"event_ticker": "KXNBAGAME-25OCT22LALGSW", "ticker": "KXNBAGAME-25OCT22LALGSW-LAL",
                "title": "Lakers vs Warriors"}]
    asked = []
    monkeypatch.setattr(get_nba_volatility_data, "get_settled_markets", lambda existing_tickers: markets)
    monkeypatch.setattr(get_nba_volatility_data, "get_multiseason_schedules",
                        lambda seasons: asked.append(seasons) or {})
    get_nba_volatility_data.main()
    assert asked == [{"2025-26"}]
