def top_sellers(sales, limit=50):
    ranked = sorted(sales.items(), key=lambda item: item[1], reverse=True)
    return ranked[:limit]


def revenue(sales, prices):
    return round(sum(prices[sku] * count for sku, count in sales.items()), 2)
