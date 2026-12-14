def count_occurrences(values, target):
    """Count how many times target occurs in values."""
    return sum(1 for value in values if value == target)
