import time


def push(send, payload, tries=5, base=0.5):
    for n in range(tries):
        try:
            return send(payload)
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(base * 2 ** n)
