"""NBA schedules for the research datasets: the league's public CDN files, backfilled from
stats.nba.com, fetched once per season the markets need.

`get_multiseason_schedules(seasons)` returns each season's `leagueSchedule` object, keyed by season
string ("2025-26"). `infer_required_seasons(markets)` gives the seasons a list of Kalshi NBA markets
spans. Each script builds its own lookup index from the schedules.
"""
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from trader.discovery.helpers import get_event_key

CURRENT_SCHEDULE_URL = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json"
ARCHIVED_SCHEDULE_URL_TEMPLATE = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2_{index}.json"
STATS_SCHEDULE_URL = "https://stats.nba.com/stats/scheduleleaguev2"
STATS_NBA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "x-nba-stats-origin": "stats",
    "x-nba-stats-token": "true",
}
REQUEST_TIMEOUT_SECONDS = 20
MAX_SCHEDULE_FETCH_WORKERS = 4
MAX_SCHEDULE_ARCHIVE_BATCHES_WITHOUT_HIT = 3

thread_local = threading.local()


def get_session():
    if not hasattr(thread_local, "session"):
        thread_local.session = requests.Session()
    return thread_local.session


def fetch_schedule_payload(url):
    response = get_session().get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()


def season_string_for_date(target_date):
    start_year = target_date.year if target_date.month >= 7 else target_date.year - 1
    end_year_suffix = str(start_year + 1)[-2:]
    return f"{start_year}-{end_year_suffix}"


def normalize_season_string(season_value):
    if season_value is None:
        return None

    season_text = str(season_value).strip()
    if not season_text:
        return None

    digits = "".join(ch if ch.isdigit() else " " for ch in season_text).split()
    if len(digits) < 2:
        return None

    start_year = digits[0]
    end_year = digits[1]
    if len(start_year) != 4:
        return None
    if len(end_year) == 4:
        end_year = end_year[-2:]
    elif len(end_year) != 2:
        return None

    return f"{start_year}-{end_year}"


def extract_normalized_season(league_schedule):
    if not league_schedule:
        return None

    season_candidates = (
        league_schedule.get("seasonYear"),
        league_schedule.get("season"),
        league_schedule.get("leagueYear"),
    )
    for candidate in season_candidates:
        normalized = normalize_season_string(candidate)
        if normalized:
            return normalized

    return None


def infer_required_seasons(markets):
    seasons = set()
    for market in markets:
        event_key = get_event_key(market.get("event_ticker"))
        if not event_key:
            continue
        target_date, _ = event_key
        normalized = normalize_season_string(season_string_for_date(target_date))
        if normalized:
            seasons.add(normalized)
    return seasons


def get_multiseason_schedules(required_seasons):
    if not required_seasons:
        return {}

    schedules_by_season = {}
    archive_index = 1
    consecutive_archive_misses = 0

    try:
        payload = fetch_schedule_payload(CURRENT_SCHEDULE_URL)
    except Exception:
        payload = None

    if payload:
        league_schedule = payload.get("leagueSchedule")
        normalized_season = extract_normalized_season(league_schedule)
        if league_schedule and normalized_season in required_seasons:
            schedules_by_season.setdefault(normalized_season, league_schedule)

    while (
        required_seasons - set(schedules_by_season)
        and consecutive_archive_misses < MAX_SCHEDULE_ARCHIVE_BATCHES_WITHOUT_HIT
    ):
        batch_urls = [
            ARCHIVED_SCHEDULE_URL_TEMPLATE.format(index=index)
            for index in range(archive_index, archive_index + MAX_SCHEDULE_FETCH_WORKERS)
        ]
        archive_index += len(batch_urls)
        found_in_batch = False

        with ThreadPoolExecutor(max_workers=MAX_SCHEDULE_FETCH_WORKERS) as executor:
            futures = {
                executor.submit(fetch_schedule_payload, url): url
                for url in batch_urls
            }
            for future in as_completed(futures):
                try:
                    payload = future.result()
                except Exception:
                    continue

                league_schedule = payload.get("leagueSchedule")
                normalized_season = extract_normalized_season(league_schedule)
                if not league_schedule or not normalized_season:
                    continue

                found_in_batch = True
                if normalized_season in required_seasons:
                    schedules_by_season.setdefault(normalized_season, league_schedule)

        if found_in_batch:
            consecutive_archive_misses = 0
        else:
            consecutive_archive_misses += 1

    missing_seasons = sorted(required_seasons - set(schedules_by_season))
    if missing_seasons:
        print(f"Warning: Missing NBA schedule data for seasons: {', '.join(missing_seasons)}")

    # Backfill from stats.nba.com — the CDN archives often lack postseason games,
    # but the stats API returns the full season including playoffs.
    for season in sorted(required_seasons):
        try:
            response = get_session().get(
                STATS_SCHEDULE_URL,
                params={"Season": season, "LeagueID": "00"},
                headers=STATS_NBA_HEADERS,
                timeout=30,
            )
            if response.status_code == 200:
                league_schedule = response.json().get("leagueSchedule")
                normalized = extract_normalized_season(league_schedule)
                if league_schedule and normalized == season:
                    schedules_by_season[season] = league_schedule
                    print(f"Loaded full schedule for {season} from stats.nba.com")
        except Exception as exc:
            print(f"Warning: stats.nba.com schedule fetch failed for {season}: {exc}")

    print(
        f"Loaded NBA schedules for {len(schedules_by_season)}/{len(required_seasons)} required seasons"
    )
    return schedules_by_season
