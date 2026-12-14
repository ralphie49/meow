def squash(values):
    marker = set()
    kept = []
    for value in values:
        if value in marker:
            continue
        marker.add(value)
        kept.append(value)
    return kept


def pairs(values):
    return [(a, b) for a, b in zip(values, values[1:])]
