def rank_of(player, scores):
    return 1 + sum(1 for other in scores if other > player)


def top_player(players):
    return max(players, key=lambda p: p["score"])["name"]
