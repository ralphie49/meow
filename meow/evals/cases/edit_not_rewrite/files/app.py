"""Tiny HTTP helper used by the sync job."""

MAX_RETRIES = 3
TIMEOUT_SECONDS = 30


def backoff(attempt):
    return min(2 ** attempt, TIMEOUT_SECONDS)


def should_retry(attempt):
    return attempt < MAX_RETRIES
