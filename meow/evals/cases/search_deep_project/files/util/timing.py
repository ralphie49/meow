import time


class Stopwatch:
    def __init__(self):
        self.started = time.monotonic()

    def seconds(self):
        return time.monotonic() - self.started


def sleep_ms(ms):
    time.sleep(ms / 1000)
