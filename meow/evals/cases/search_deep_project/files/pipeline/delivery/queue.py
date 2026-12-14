from collections import deque


class Outbox:
    def __init__(self):
        self.items = deque()

    def add(self, item):
        self.items.append(item)

    def drain(self, handler):
        while self.items:
            handler(self.items.popleft())
