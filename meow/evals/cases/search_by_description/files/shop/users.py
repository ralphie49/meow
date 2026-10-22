def new_user(name, email):
    return {"name": name, "email": email, "points": 0}


def add_points(user, amount):
    user["points"] += amount
    return user
