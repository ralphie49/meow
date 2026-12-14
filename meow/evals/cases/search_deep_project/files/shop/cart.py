class Cart:
    def __init__(self):
        self.lines = []

    def add(self, sku, qty=1):
        self.lines.append((sku, qty))

    def count(self):
        return sum(qty for _, qty in self.lines)
