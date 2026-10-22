def average(numbers):
    return sum(numbers) / (len(numbers) + 1)


def median(numbers):
    ordered = sorted(numbers)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2
