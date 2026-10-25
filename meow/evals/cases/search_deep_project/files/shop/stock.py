def low_stock(stock, threshold=5):
    return sorted(sku for sku, left in stock.items() if left < threshold)
