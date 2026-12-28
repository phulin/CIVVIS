"""Run pinned GOTM attachment pairs with the GOTM probe and a separate mirror audit."""

import argparse
import json
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

from plots import check, edge_across, identify_lakes, read_map
from series import crosscheck, history

CASE_ERRORS = (
    ValueError,
    KeyError,
    IndexError,
    OSError,
    struct.error,
    zlib.error,
    subprocess.SubprocessError,
)
HERE = Path(__file__).resolve().parent


def build(root, harness, tmp):
    result = subprocess.run(
        [
            "cargo",
            "build",
            "--locked",
            "--profile",
            "ci",
            "--features",
            "developer-tools",
            "--lib",
            "--message-format=json-render-diagnostics",
        ],
        cwd=root,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    libs = {}
    for line in result.stdout.splitlines():
        msg = json.loads(line)
        for filename in msg.get("filenames", []):
            if filename.endswith(".rlib"):
                libs[msg["target"]["name"]] = Path(filename)
    for source in [harness / "probe.rs", HERE / "state.rs"]:
        subprocess.run(
            [
                "rustc",
                "--edition=2021",
                str(source),
                "-L",
                f"dependency={libs['serde_json'].parent}",
                "--extern",
                f"serde_json={libs['serde_json']}",
                "--extern",
                f"civvis={libs['civvis']}",
                "-o",
                str(tmp / source.stem),
            ],
            cwd=root,
            check=True,
        )


def setup(root, harness, tmp, folder):
    global replay, save, types, vocab, bin_dir, inputs
    sys.path.insert(0, str(harness))
    import replay
    import save

    types = save.vocabulary(root)
    vocab = json.loads((root / "tools/civ6_control/vocab.json").read_text())
    bin_dir = tmp
    inputs = folder


@lru_cache(maxsize=3)
def load(key, expected):
    check(key.isdecimal(), "expected numeric attachment ID")
    path = inputs / (key + ".Civ6Save")
    check(replay.digest(path) == expected, "attachment digest mismatch")
    core, seat = save.game_core(path)
    board = read_map(core, types)
    identify_lakes(board, replay.neighbors)
    return seat, history(core, save), board


def snapshot(info):
    seat, h, board = info
    last = max(h["stats"]["Score"])
    check(
        1 <= last <= 5000 and 2 <= h["players"] <= 64, "unsupported turn or seat count"
    )
    seat = dict(seat, local_player=0, players=h["players"], walled=not board["wrap"])
    linked = {(c["id"], c["plot"]): c for c in h["cities"]}
    sites = board["sites"]
    cities = []
    labels = set(h["totals"].get("UnitsTrainedByType", {}))
    for center in sites:
        if center["type"] != "DISTRICT_CITY_CENTER":
            continue
        city_id, i = center["city"], center["plot"]
        old = linked.get((city_id, i), {})
        pop = old.get("population", {})
        built = old.get("built", {})
        t = built.get("TurnFounded", {}).get("")
        check(t is None or 1 <= t <= last, "invalid founding turn")
        c = {
            "id": city_id,
            "plot": i,
            "x": i % board["width"],
            "y": i // board["width"],
            "founded": t,
            "appeared": t or min(pop, default=last + 1) - 1,
            "pop": pop.get(last, 1),
            "pop_known": last in pop,
            "districts": [],
            "buildings": sorted(built.get("BuildingsBuiltByType", {})),
            "wonders": [],
        }
        labels.update(c["buildings"])
        check(1 <= c["pop"] <= 10000, "invalid population")
        for site in sites:
            if site["city"] != city_id or site["type"] == "DISTRICT_CITY_CENTER":
                continue
            j = site["plot"]
            p = board["plots"][j]
            if site["type"] == "DISTRICT_WONDER":
                if not site["complete"]:
                    continue
                label = p.get("wonder_type")
                check(label, "missing wonder label")
                c["wonders"].append(
                    {"plot": j, "type": label, "x": p["x"], "y": p["y"]}
                )
            else:
                label = site["type"]
                c["districts"].append(dict(site, x=p["x"], y=p["y"]))
            labels.add(label)
        cities.append(c)
    cities.sort(key=lambda c: (c["appeared"], c["id"]))
    check(len({c["id"] for c in cities}) == len(cities) <= 512, "ambiguous city roster")
    for n, c in enumerate(cities):
        c["capital"] = n == 0
    state = {"seat": seat, "turn": last, "cities": cities}
    for key, field in [("Gold", "gold"), ("Favor", "favor"), ("DiploVP", "dvp")]:
        if last in h["stats"].get(key, {}):
            state[field] = h["stats"][key][last]
    gov = h["totals"].get("CurrentGovernment", {})
    if len(gov) == 1:
        state["government"] = next(iter(gov))
    return {"state": state, "labels": sorted(labels), "board": dict(board, turn=last)}


def matching(start, end):
    a, ha, ma = start
    b, hb, mb = end
    check(a == b and ha["players"] == hb["players"], "different seats")
    check(
        all(ma[k] == mb[k] for k in ("width", "height", "wrap")),
        "different map dimensions",
    )
    check(
        len(ha["stats"]["Score"]) == 1
        and min(ha["stats"]["Score"]) == min(hb["stats"]["Score"])
        and not ha["cities"],
        "start already in progress",
    )
    check(len(hb["stats"]["Score"]) > 1, "no later observations")
    # Sea level, volcanoes and floods can alter terrain. Distinguish
    # inundation from a different map by checking permanent land as well.
    pairs = list(zip(ma["plots"], mb["plots"], strict=True))
    same = sum(p["t"] == q["t"] for p, q in pairs)
    dry = [(p, q) for p, q in pairs if not p["w"] and not q["w"]]
    check(
        same >= 0.9 * len(pairs)
        and dry
        and sum(p["t"] == q["t"] for p, q in dry) >= 0.97 * len(dry),
        "different terrain",
    )
    return len(pairs) - same


def observations(hist):
    # An Industrial era start can have its first observation on turn 196.
    offset = min(hist["stats"]["Score"]) - 1
    aligned = {
        "stats": {
            key: {t - offset: v for t, v in vals.items()}
            for key, vals in hist["stats"].items()
        },
        "graphs": {
            "ERASCORE": [(t - offset, v) for t, v in hist["graphs"]["ERASCORE"]]
        },
    }
    rows = replay.frames(aligned, [])
    for row in rows:
        row["turn"] += offset
        t = row["turn"]
        now = {
            c["id"]: c["population"][t] for c in hist["cities"] if t in c["population"]
        }
        row.update(cities=len(now), population=list(now.values()), roster=sorted(now))
    return rows


def intervals(turns, limit):
    # The original score probe adds cities monotonically. Start a new
    # instance whenever one leaves, even if another arrived on the same turn.
    blocks = []
    for row in turns:
        if (
            not blocks
            or not set(blocks[-1][-1]["roster"]).issubset(row["roster"])
            or (row["cities"] > limit and blocks[-1][-1]["cities"] <= limit)
        ):
            blocks.append([])
        blocks[-1].append(row)
    return blocks


def extra_foundings(hist, orders, opening):
    # For a founding after a loss, reconstruct the roster of that particular
    # turn. A city with its first population on t+1 appeared during turn t.
    have = {(x["turn"], x["plot"]) for x in orders}
    extra = []
    for c in hist["cities"]:
        t = c["founded"]
        if not t or (t, c["plot"]) in have:
            continue
        active = [
            other
            for other in hist["cities"]
            if t in other["population"]
            or (other.get("founded") == t and other["id"] < c["id"])
        ]
        extra.append(
            {"turn": t, "plot": c["plot"], "prior": [k["plot"] for k in active]}
        )
    if not extra:
        return []
    check(
        all(
            0 <= i < len(opening["board"]["plots"])
            for r in extra
            for i in [*r["prior"], r["plot"]]
        ),
        "bad city position",
    )
    return invoke("state", {"opening": opening, "orders": extra})


def invoke(name, data):
    result = subprocess.run(
        [str(bin_dir / name)],
        input=json.dumps(data),
        text=True,
        capture_output=True,
        timeout=100,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"{name} exited {result.returncode}")
    return json.loads(result.stdout)


def predict(a, b, hist):
    cities = b["state"]["cities"]
    check(cities, "no surviving cities")
    turns = observations(hist)
    chunks = intervals(turns, len(cities))
    data = {
        "seat": b["state"]["seat"],
        "cities": cities,
        "start": a["board"],
        "end": b["board"],
        "items": b["labels"],
        "turns": chunks[0],
        "religion_turn": next(
            (t for t, v in hist["graphs"].get("TOTALRELIGIONSFOUNDED", []) if v), None
        ),
    }
    result = invoke("probe", data)
    check(
        len(result["found"]) == sum(c["founded"] is not None for c in cities),
        "founding count mismatch",
    )
    for block in chunks[1:]:
        score_cities = cities
        if block[-1]["cities"] > len(cities):
            # Use actual occupied plots from this interval as the score slots.
            score_cities = []
            for c in hist["cities"]:
                if c["id"] in block[-1]["roster"]:
                    i = c["plot"]
                    p = a["board"]["plots"][i]
                    score_cities.append(
                        {
                            "id": c["id"],
                            "plot": i,
                            "x": p["x"],
                            "y": p["y"],
                            "appeared": min(c["population"]) - 1,
                            "founded": None,
                            "pop": 1,
                            "districts": [],
                            "wonders": [],
                            "buildings": [],
                        }
                    )
        partial = invoke("probe", dict(data, turns=block, cities=score_cities))
        result["timeline"].extend(partial["timeline"])
    data["turns"] = turns
    check(len(result["timeline"]) == len(turns), "timeline mismatch")
    report = replay.analyze(data, result)
    for i, row in enumerate(report["score"]):
        if i and turns[i]["roster"] != turns[i - 1]["roster"]:
            row.pop("model_delta", None)
            row.pop("host_delta", None)
            row["skip"] = "city roster changed"
    active = {c["id"] for c in cities}
    missing = [
        min(c["population"])
        for c in hist["cities"]
        if c["id"] not in active and c["population"]
    ]
    if missing:
        report["founded"] = [
            r for r in report["founded"] if r["turn"] < min(missing) - 1
        ]
    report["founded"].extend(extra_foundings(hist, report["founded"], a))
    report["founded"].sort(key=lambda r: r["turn"])
    report["founding_events"] = sum(hist["stats"].get("CitiesFounded", {}).values())
    for group in ["districts", "wonders"]:
        tested = {r["plot"] for r in report[group]}
        report["untested_" + group] = [
            s["plot"] for c in cities for s in c[group] if s["plot"] not in tested
        ]
    placement_controls(report, data)
    return report


def placement_controls(report, data):
    # A precondition might have been true only when construction started.
    # Preserve the original rejection and report a one-variable sensitivity test.
    board = data["end"]
    start = data["start"]["plots"]
    for site in report["districts"] + report["wonders"]:
        if site["legal"] or site["acquired_city"]:
            continue
        i = site["plot"]
        tag = site["type"]
        ring = list(replay.neighbors(board, i))
        plots = list(board["plots"])
        changed = []
        if tag == "DISTRICT_CANAL":
            site["adjacent_panama"] = any(
                plots[j].get("wonder_type") == "BUILDING_PANAMA_CANAL" for j in ring
            )
            continue
        if tag.startswith("DISTRICT_") and plots[i].get("r") in {
            "RESOURCE_WHEAT",
            "RESOURCE_STONE",
            "RESOURCE_CATTLE",
            "RESOURCE_SHEEP",
            "RESOURCE_BANANAS",
        }:
            label = "remove_bonus_resource"
            plots[i] = plots[i].copy()
            plots[i].pop("r")
            changed.append(i)
        elif tag in {"BUILDING_STONEHENGE", "BUILDING_GREAT_ZIMBABWE"}:
            res = (
                "RESOURCE_STONE" if tag == "BUILDING_STONEHENGE" else "RESOURCE_CATTLE"
            )
            label = "restore_opening_resource"
            for j in ring:
                if start[j].get("r") == res and not plots[j].get("r"):
                    plots[j] = dict(plots[j], r=res)
                    changed.append(j)
        elif tag == "BUILDING_TEMPLE_ARTEMIS":
            label = "assume_camp"
            for j in ring:
                if start[j].get("r") in {
                    "RESOURCE_DEER",
                    "RESOURCE_IVORY",
                    "RESOURCE_FURS",
                    "RESOURCE_HONEY",
                    "RESOURCE_TRUFFLES",
                }:
                    plots[j] = dict(plots[j], im="IMPROVEMENT_CAMP")
                    changed.append(j)
                    break
        elif tag in {"BUILDING_STATUE_LIBERTY", "BUILDING_SYDNEY_OPERA_HOUSE"}:
            label = "restore_opening_shore"
            for j in ring:
                if plots[j]["w"] and not start[j]["w"]:
                    plots[j] = dict(plots[j], t=start[j]["t"], w=False, lk=False)
                    changed.append(j)
        if changed:
            control = invoke(
                "probe", dict(data, turns=[], end=dict(board, plots=plots))
            )
            legal = next(
                t["legal"]
                for t in control["wonders"] + control["placements"]
                if t["plot"] == i
            )
            site["control"] = {"change": label, "plots": changed, "legal": legal}


def seam_control(snap, stats):
    board = snap["board"]
    targets = {r[0] for r in stats["fields"].get("riverside", {}).get("examples", [])}
    if not board["wrap"] or not targets:
        return
    rows = []
    for shift in (0, -1, 2, 10):
        plots = [dict(p, x=(p["x"] + shift) % board["width"]) for p in board["plots"]]
        # Input plot order stays fixed. Only x changes. Ignore city effects.
        rotated = dict(
            snap, board=dict(board, plots=plots), state=dict(snap["state"], cities=[])
        )
        result = invoke("state", [rotated])[0]
        for i in sorted(targets):
            rows.append(
                {
                    "plot": i,
                    "shift": shift,
                    "x": plots[i]["x"],
                    "y": plots[i]["y"],
                    "host": plots[i]["ri"],
                    "river_mask": result["plots"][i][6],
                    "model": result["plots"][i][7],
                }
            )
    stats["seam_control"] = rows


def inspect_state(snap, result):
    stats = {}

    def test(key, where, expected, actual):
        row = stats.setdefault(key, {"checked": 0, "diffs": 0, "examples": []})
        row["checked"] += 1
        if expected != actual:
            row["diffs"] += 1
            if len(row["examples"]) < 8:
                row["examples"].append([where, expected, actual])

    board = snap["board"]
    state = snap["state"]
    player = result["player"]
    for k in ("turn", "gold", "dvp", "favor"):
        if k in state:
            test(k, 0, state[k], player[k])
    test("wrap", 0, board["wrap"], player["wrap"])
    for k, prefix in (
        ("speed", "GAMESPEED_"),
        ("civ", "CIVILIZATION_"),
        ("government", "GOVERNMENT_"),
    ):
        token = state.get(k) or state["seat"].get(k)
        if token:
            test(
                k,
                0,
                result["civ_key"] if k == "civ" else token.removeprefix(prefix).lower(),
                player[k],
            )
    plots = board["plots"]
    unknown = Counter()
    for i, (p, t) in enumerate(zip(plots, result["plots"], strict=True)):
        test("plot", i, True, t is not None)
        if t is None:
            continue
        for key, code in p.get("unknown", {}).items():
            unknown[key + "_" + code] += 1
        terrain = vocab["terrains"][p["t"]]
        test("terrain", i, "lake" if p.get("lk") else terrain["terrain"], t[0])
        test("hills", i, terrain["hills"], t[1])
        for key, table, actual in [("f", "features", t[2]), ("r", "resources", t[3])]:
            if key in p:
                if p[key] in vocab[table]:
                    name = vocab[table][p[key]]
                    if key == "r" and name in result["hidden"]:
                        unknown["visibility_" + p[key]] += 1
                    else:
                        test(table, i, name, actual)
                else:
                    unknown[p[key]] += 1
            elif key not in p.get("unknown", {}) and actual is not None:
                test(table, i, None, actual)
        if p.get("im"):
            name = p["im"].removeprefix("IMPROVEMENT_").lower()
            alias = {
                "beach_resort": "seaside_resort",
                "mountain_road": "qhapaq_nan",
                "pyramid": "nubian_pyramid",
            }
            test("improvement", i, alias.get(name, name), t[4])
        if p.get("im") or p.get("p") or t[5]:
            test("pillaged", i, p["p"], t[5])
        if p["rv"] and p["w"]:
            unknown["water_river_edges"] += 1
        elif p["rv"] or t[6] & 7:
            water = sum(
                bit
                for bit in (1, 2, 4)
                if (j := edge_across(board, i, bit)) is not None and plots[j]["w"]
            )
            if water & p["rv"]:
                unknown["edge_into_water"] += 1
            test("river_edges", i, p["rv"] & ~water, t[6] & 7)
        test("riverside", i, p["ri"], t[7])
        if p.get("o") == 0:
            test("owner_city", i, p["oc"], t[8])
    cities = {c["id"]: c for c in result["cities"]}
    test("city_roster", 0, sorted(c["id"] for c in state["cities"]), sorted(cities))
    for c in state["cities"]:
        i = c["id"]
        if i not in cities:
            continue
        actual = cities[i]
        test("city_position", i, [c["x"], c["y"]], [actual["x"], actual["y"]])
        if c["pop_known"]:
            test("population", i, c["pop"], actual["population"])
        for tag in c["buildings"]:
            key = result["keys"].get(tag)
            if key == "building:palace":
                unknown["positional_palace"] += 1
            elif key and key.startswith("building:"):
                test(
                    "building",
                    i,
                    key[9:],
                    key[9:] if key[9:] in actual["buildings"] else None,
                )
            else:
                unknown[tag] += 1
        for group, index in [("districts", 9), ("wonders", 10)]:
            for site in c[group]:
                if not site.get("complete", True):
                    continue
                key = result["keys"].get(site["type"])
                j = site["plot"]
                if key and result["plots"][j]:
                    test(group, j, key.partition(":")[2], result["plots"][j][index])
                else:
                    unknown[site["type"]] += 1
    return {
        "fields": stats,
        "unknown": dict(unknown),
        "unmapped": sorted(set(result["unmapped"])),
    }


def audit(case):
    name, bbg, starts, finish, digest = case
    report = {"game": name, "bbg": bbg, "finish": finish, "digest": digest}
    try:
        end = load(finish, digest)
        header = (
            (inputs / (finish + ".Civ6Save"))
            .read_bytes()
            .split(b"\x00\x00\x01\x00\x78\x9c", 1)[0]
        )
        report["mode_labels"] = sorted(
            {
                s.decode("ascii")
                for s in re.findall(rb"LOC_GAMEMODE_([A-Z0-9_]+?)_NAME", header)
            }
        )
        report["bbg_header"] = bool(
            re.search(rb"Better Balanced Game", header, re.IGNORECASE)
        )
        report["bbg"] = bbg or report["bbg_header"]
        b = snapshot(end)
        report.update(
            turn=b["state"]["turn"],
            observations=len(end[1]["stats"]["Score"]),
            crosscheck=crosscheck(end[1]),
        )
        candidates = []
        failures = []
        for key, h in starts.items():
            if not h:
                continue
            try:
                opening = load(key, h)
                delta = matching(opening, end)
                candidates.append((delta, key, opening))
            except (ValueError, KeyError, OSError) as exc:
                failures.append(str(exc))
        if candidates:
            delta, key, opening = min(candidates)
            a = snapshot(opening)
            report.update(start=key, changed_terrain=delta)
            try:
                report["model"] = predict(a, b, end[1])
            except CASE_ERRORS as exc:
                report["prediction_error"] = f"{type(exc).__name__} {exc}"
        else:
            report["prediction_error"] = (
                "one observation only"
                if report["observations"] == 1
                else ", ".join(sorted(set(failures))) or "no opening"
            )
        snapshots = [b, a] if candidates else [b]
        readings = invoke("state", snapshots)
        for label, snap, r in zip(
            ["finish_state", "start_state"][: len(snapshots)],
            snapshots,
            readings,
            strict=True,
        ):
            report[label] = inspect_state(snap, r)
            seam_control(snap, report[label])
    except CASE_ERRORS as exc:
        report["error"] = f"{type(exc).__name__} {exc}"
    return report


def cases(index):
    return [
        (g["game"], g["bbg"], g["starts"], ix, digest)
        for g in index.values()
        for ix, digest in g["finishes"].items()
        if digest
    ]


def run_catalog(index, out, args, jobs):
    todo = cases(index)
    check(todo, "empty inventory")
    check(all(t[3].isdecimal() for t in todo), "expected numeric attachment IDs")
    check(len({t[3] for t in todo}) == len(todo), "duplicate submission")
    out.mkdir(parents=True)
    with ProcessPoolExecutor(
        max_workers=jobs, initializer=setup, initargs=args
    ) as pool:
        for row in pool.map(audit, todo):
            (out / (row["finish"] + ".json")).write_text(
                json.dumps(row, separators=(",", ":")) + "\n"
            )
            print(
                row["game"],
                row["finish"],
                row.get("error", row.get("prediction_error", "ok")),
                flush=True,
            )


def unmatched_start(record):
    key, digest = record
    try:
        snap = snapshot(load(key, digest))
        state = inspect_state(snap, invoke("state", [snap])[0])
        return key, state
    except CASE_ERRORS as exc:
        return key, {"error": f"{type(exc).__name__} {exc}"}


def revision(root):
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode:
        return "unversioned"
    rev = proc.stdout.strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root):
        rev += " (dirty)"
    return rev


def main():
    from report import summarize

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE.parents[1])
    parser.add_argument("--harness", type=Path, default=HERE.parent / "gotm")
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--saves", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    opt = parser.parse_args()
    check(opt.jobs >= 1, "need a positive worker count")
    root = opt.root.resolve()
    harness = opt.harness.resolve()
    check(
        (harness / "probe.rs").is_file(),
        "point --harness at tools/gotm from the replay harness",
    )
    index = json.loads(opt.inventory.read_text())
    check(not opt.out.exists(), "choose an unused output path")
    check(cases(index), "no local submissions in inventory")
    meta = {
        "engine": revision(root),
        "harness": revision(harness),
        "archive": revision(HERE),
    }
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        build(root, harness, scratch)
        args = (root, harness, scratch, opt.saves.resolve())
        run_catalog(index, opt.out / "cases", args, opt.jobs)
        rows = [
            json.loads(p.read_text())
            for p in sorted((opt.out / "cases").glob("*.json"))
        ]
        used = {r["start"] for r in rows if "start_state" in r}
        remaining = {
            (k, v)
            for g in index.values()
            for k, v in g["starts"].items()
            if v and k not in used
        }
        setup(*args)
        extras = dict(unmatched_start(pair) for pair in sorted(remaining))
    check(revision(root) == meta["engine"], "engine revision changed during run")
    for name, obj in [
        ("inventory", index),
        ("other_starts", extras),
        ("revisions", meta),
    ]:
        (opt.out / (name + ".json")).write_text(json.dumps(obj, indent=2) + "\n")
    summarize(opt.out, rows, extras, index, meta)
    errors = [
        r["finish"]
        for r in rows
        if r.get("error") or ("model" not in r and r.get("observations") != 1)
    ]
    errors.extend(k for k, v in extras.items() if "error" in v)
    if errors:
        sys.exit(f"{len(errors)} incomplete cases — inspect the output directory")


if __name__ == "__main__":
    main()
