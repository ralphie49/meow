def report_line(name, score):
    return f"{name:<20}{score:>5}"


def report(players):
    return "\n".join(report_line(p["name"], p["score"]) for p in players)
