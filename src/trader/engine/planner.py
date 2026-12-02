"""The daily plan: fetch today's NBA games, register a pre-game job 15 minutes before each tip-off,
and recover the plan after a restart (games already handled are never evaluated again).
"""
import logging
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from apscheduler.triggers.date import DateTrigger

from trader.engine import nba_scheduler
from trader.engine import cycle, records, state


EASTERN = ZoneInfo("America/New_York")
SCHEDULE_RETRY_MINUTES = 10


def _register_job(scheduler, client, portfolio, high_water, game_entry, trigger_dt, dry_run):
    scheduler.add_job(
        cycle.pre_game_job,
        trigger=DateTrigger(run_date=trigger_dt),
        args=[client, portfolio, high_water, scheduler, game_entry, dry_run],
        id=game_entry['game_id'],
        replace_existing=True,
        misfire_grace_time=state.SETTINGS.PRE_GAME_MISFIRE_GRACE_SECONDS,
        coalesce=True,
    )
    logging.info(
        f"Scheduled: {game_entry['away_team']} @ {game_entry['home_team']} "
        f"triggers at {trigger_dt.isoformat()} UTC"
    )


def setup_daily_schedule(client, portfolio, high_water, scheduler, dry_run=True):
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    now = datetime.now(timezone.utc)

    existing = records.load_schedule()

    # On restart with an existing schedule for today, recover unfired jobs
    if existing.get('date') == today:
        logging.info("Recovering schedule from disk...")
        recovered = 0
        for game_id, game in existing.get('games', {}).items():
            if game.get('fired'):
                continue

            trigger_dt = datetime.fromisoformat(game['trigger_time_utc'])
            tip_off_dt = datetime.fromisoformat(game['tip_off_utc'].replace('Z', '+00:00'))

            if trigger_dt > now:
                _register_job(scheduler, client, portfolio, high_water, game, trigger_dt, dry_run)
                recovered += 1
            elif tip_off_dt > now:
                # Missed the T-15 window but game hasn't started — fire immediately
                logging.info(f"Missed T-15 for {game['away_team']} @ {game['home_team']}. Firing now.")
                cycle.pre_game_job(client, portfolio, high_water, scheduler, game, dry_run)
                recovered += 1

        logging.info(f"Recovered {recovered} jobs from disk.")
        return

    # Fresh day — fetch schedule and build new job list
    games_today = nba_scheduler.get_schedule(client)
    if games_today is None:
        # A failed fetch is NOT "no games": never persist an empty day for it.
        logging.critical("Schedule fetch FAILED -- no games will be scheduled until it succeeds. "
                         f"Retrying in {SCHEDULE_RETRY_MINUTES} min.")
        records.event("CRITICAL", "schedule_fetch_failed", "NBA schedule unavailable; retrying")
        scheduler.add_job(
            setup_daily_schedule, trigger=DateTrigger(run_date=now + timedelta(minutes=SCHEDULE_RETRY_MINUTES)),
            args=[client, portfolio, high_water, scheduler, dry_run],
            id='schedule-retry', replace_existing=True,
            misfire_grace_time=state.SETTINGS.SCHEDULE_RETRY_MISFIRE_GRACE_SECONDS, coalesce=True)
        return
    if not games_today:
        logging.info("No NBA games today.")
        records.save_schedule({'date': today, 'games': {}})
        return

    open_markets = client.fetch_nba_markets()
    open_tricodes = {m['ticker'].split('-')[-1] for m in open_markets}

    schedule = {'date': today, 'games': {}}
    scheduled = 0

    for game in games_today:
        home_tri = game['homeTeam']['teamTricode']
        away_tri = game['awayTeam']['teamTricode']
        tip_off_utc = game.get('gameTimeUTC')

        if not tip_off_utc:
            continue

        # Skip games whose Kalshi markets aren't open yet
        if home_tri not in open_tricodes or away_tri not in open_tricodes:
            logging.info(f"Skipping {away_tri} @ {home_tri}: Kalshi markets not open.")
            continue

        clean_time = tip_off_utc.replace('Z', '+00:00')
        tip_off_dt = datetime.fromisoformat(clean_time)
        trigger_dt = tip_off_dt - timedelta(minutes=15)

        # Keyed by the game's US/Eastern date, not the UTC run date, so the same game
        # keeps the same id (and client_order_id) across the midnight-UTC rollover.
        game_id = f"{tip_off_dt.astimezone(EASTERN).date().isoformat()}-{home_tri}-{away_tri}"
        # The schedule is rebuilt each day and the lookahead window overlaps, so carry
        # over games already handled -- never evaluate (or order) the same game twice.
        already_fired = existing.get('games', {}).get(game_id, {}).get('fired', False)
        game_entry = {
            'game_id': game_id,
            'home_team': home_tri,
            'away_team': away_tri,
            'tip_off_utc': tip_off_utc,
            'trigger_time_utc': trigger_dt.isoformat(),
            'fired': already_fired
        }
        schedule['games'][game_id] = game_entry
        if already_fired:
            logging.info(f"Skipping {away_tri} @ {home_tri}: already handled earlier.")
            continue

        if trigger_dt <= now:
            if tip_off_dt > now:
                logging.info(f"Already past T-15 for {away_tri} @ {home_tri}. Firing immediately.")
                records.save_schedule(schedule)
                cycle.pre_game_job(client, portfolio, high_water, scheduler, game_entry, dry_run)
                if not dry_run:
                    schedule['games'][game_id]['fired'] = True
                scheduled += 1
        else:
            _register_job(scheduler, client, portfolio, high_water, game_entry, trigger_dt, dry_run)
            scheduled += 1

    records.save_schedule(schedule)
    logging.info(f"Daily setup complete. {scheduled} game(s) scheduled.")
