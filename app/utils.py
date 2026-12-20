import datetime as dt


def utcnow() -> dt.datetime:
    """Naive UTC 'now' без tzinfo: SQLite хранит DateTime без часового пояса."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
