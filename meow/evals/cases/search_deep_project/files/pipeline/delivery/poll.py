import time


def wait_until(check, tries=5, pause=1.0):
    """Check a condition a few times with the same pause between checks."""
    for _ in range(tries):
        if check():
            return True
        time.sleep(pause)
    return False
