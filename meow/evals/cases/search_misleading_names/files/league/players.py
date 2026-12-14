def new_player(name):
    return {"name": name, "score": 0}


def add_points(player, points):
    player["score"] += points
    return player
