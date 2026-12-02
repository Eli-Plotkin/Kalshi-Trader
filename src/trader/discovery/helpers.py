from datetime import datetime


def parse_event_ticker(event_ticker):
    # Kalshi inputs can be either an event ticker
    # ("KXNBAGAME-26JAN14LALBOS") or a market ticker
    # ("KXNBAGAME-26JAN14LALBOS-LAL"). Drop the market-side suffix first.
    ticker_root = event_ticker.rsplit('-', 1)[0] if event_ticker.count('-') >= 2 else event_ticker
    clean_ticker = ticker_root.replace('-', '')

    if "KXNBAGAME" not in clean_ticker:
        return None, None

    remainder = clean_ticker[len("KXNBAGAME"):]
    teams_str = remainder[-6:]
    raw_date_str = remainder[:-6]
    target_date = datetime.strptime(raw_date_str, "%y%b%d").date()
    matchup = tuple(sorted((teams_str[:3], teams_str[3:])))

    return target_date, matchup


def get_event_key(event_ticker):
    try:
        target_date, matchup = parse_event_ticker(event_ticker)
    except (ValueError, AttributeError):
        return None
    if not target_date or not matchup:
        return None
    return target_date, matchup
