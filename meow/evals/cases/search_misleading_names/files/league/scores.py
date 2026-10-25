"""Scores: the highest score, the three highest scores and so on are shown on the scoreboard page."""


def highest_score_name(players):
    best = max(players, key=lambda player: player["score"])
    return best["name"]


def count_scores_above(scores, limit):
    return sum(1 for score in scores if score > limit)


def three_highest_scores_label(scores):
    # TODO: show the three highest scores here
    return "Top 3 coming soon"
