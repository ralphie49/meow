def score_summary(scores):
    """Average of the scores, plus the lowest and the highest."""
    return {"mean": sum(scores) / len(scores), "low": min(scores), "high": max(scores)}


def scores_in_order(scores):
    return sorted(scores)
