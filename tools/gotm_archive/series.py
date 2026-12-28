"""Summary observations and city ownership intervals, including cities since lost."""

from collections import Counter

from plots import check


def history(core, save):
    token = save.SUMMARY
    r = save.Reader(core, core.index(token) + len(token))
    check(r.read("I") == (3,), "unsupported graph format")
    graphs = {}
    for _ in range(r.count(256)):
        key = r.string().removeprefix("REPLAYDATASET_")
        r.string()
        r.read("iBi")
        points = []
        for _ in range(r.count()):
            pid, t, q = r.read("iii")
            if pid == 0:
                points.append((t, q / 256))
        graphs[key] = points
    check(r.read("40s")[0] == bytes(8) + token * 2, "summary boundary")
    version, count = r.read("II")
    check(version == 0 and count < 4096, "unsupported objects")
    for _ in range(r.count(4096)):
        for _ in range(3):
            r.string()
        r.read("I")
    check(r.count() == count, "object count mismatch")
    cities = {}
    players = {}
    for _ in range(count):
        uid, seat = r.read("ii")
        kind = r.string()
        r.string()
        pid, _, slot, generation, plot, _, _ = r.read("hhhhiii")
        if kind == "Player":
            players[pid] = uid
        elif kind == "City" and seat == 0:
            cities[uid] = {
                "plot": plot,
                "id": generation << 16 | (slot & 65535),
                "built": {},
                "population": {},
            }
    totals = {}
    for _ in range(r.count()):
        key = r.string()
        uid, _, _, value, _ = r.read("iiBii")
        item = r.string()
        if uid == players[0] or uid in cities:
            dest = totals if uid == players[0] else cities[uid]["built"]
            dest.setdefault(key, {})[item] = value
    stats = {}
    for _ in range(r.count()):
        key = r.string()
        uid, _ = r.read("ii")
        length = r.count(10000)
        points = dict(r.read("ii") for _ in range(length))
        check(len(points) == length, "duplicate turn")
        if uid == players[0]:
            stats[key] = points
        elif uid in cities and key == "Population":
            cities[uid]["population"] = points
    check(r.read("16s")[0] == token, "object boundary")
    for c in cities.values():
        c["founded"] = c["built"].get("TurnFounded", {}).get("")
    return {
        "players": len(players),
        "stats": stats,
        "graphs": graphs,
        "cities": list(cities.values()),
        "totals": totals,
    }


def crosscheck(hist):
    # These are two observations from Civ VI, independent of the model.
    names = {
        "SCIENCEPERTURN": "Science",
        "CULTURE": "Culture",
        "FAITHPERTURN": "Faith",
        "TOTALGOLD": "Gold",
        "SCOREPERTURN": "Score",
        "TOTALCITIESBUILT": "CitiesFounded",
        "TOTALCITIESCAPTURED": "CitiesConquered",
        "TOTALCOMBATS": "Combats",
        "TOTALUNITSDESTROYED": "UnitsKilled",
        "TOTALPLAYERUNITSDESTROYED": "UnitsLost",
        "TOTALDISTRICTSBUILT": "DistrictsConstructed",
        "TOTALBUILDINGSBUILT": "BuildingsConstructed",
        "TOTALWONDERSBUILT": "WondersConstructed",
        "GREATPEOPLEEARNED": "GreatPeopleEarned",
    }
    rows = {}
    for key, name in names.items():
        if key not in hist["graphs"]:
            continue
        values = Counter()
        for t, n in hist["graphs"][key]:
            values[t] += int(n)
        stats = hist["stats"].get(name, {})
        turns = sorted(set(stats) | set(values))
        rows[name] = {
            "checked": len(turns),
            "diffs": [
                [t, stats.get(t), values.get(t)]
                for t in turns
                if stats.get(t) != values.get(t)
            ],
        }
    return rows
