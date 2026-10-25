from datetime import date, timedelta


def next_match(start, days=7):
    return start + timedelta(days=days)


def season_label(today=None):
    today = today or date.today()
    return f"{today.year}/{today.year + 1}"
