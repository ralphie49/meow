def clamp(value, low, high):
    return max(low, min(high, value))


def average(numbers):
    return sum(numbers) / len(numbers) if numbers else 0.0


def percent(part, whole):
    return 100.0 * part / whole if whole else 0.0
