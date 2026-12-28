"""Replay Game of the Month save pairs on a selected CIVVIS checkout."""

import argparse
import hashlib
import json
import struct
import subprocess
import sys
import zlib
from collections import Counter
from pathlib import Path

from save import board, game_core, history, require, vocabulary

HERE = Path(__file__).resolve().parent


def load(path, types):
    core, seat = game_core(path)
    return seat, history(core), board(core, types)


def frames(hist, cities):
    stats = hist["stats"]
    era = dict(hist["graphs"]["ERASCORE"])
    rows = []
    cumulative = Counter()
    for t in range(1, max(stats["Score"]) + 1):
        # The score snapshot precedes construction credited to this turn.
        changes = {
            k: stats.get(k, {}).get(t - 1, 0)
            for k in (
                "BuildingsConstructed",
                "DistrictsConstructed",
                "WondersConstructed",
                "GreatPeopleEarned",
                "CitiesFounded",
            )
        }
        cumulative.update(changes)
        population = [c["population"][t] for c in cities if c["appeared"] < t]
        require(
            all(
                0 <= n <= 10000
                for n in (
                    *cumulative.values(),
                    stats["TechsAcquired"][t],
                    stats["CivicsAcquired"][t],
                )
            ),
            "invalid score inputs",
        )
        require(era[t].is_integer(), "fractional era score")
        rows.append(
            {
                "turn": t,
                "cities": len(population),
                "population": population,
                "era": int(era[t]),
                "buildings": cumulative["BuildingsConstructed"],
                "people": cumulative["GreatPeopleEarned"],
                "wonders": cumulative["WondersConstructed"],
                "techs": stats["TechsAcquired"][t],
                "civics": stats["CivicsAcquired"][t],
                "changes": changes,
                "score": stats["Score"][t],
            }
        )
    return rows


def prepare(start, end):
    seat, opening, initial = start
    finish, hist, final = end
    require(seat == finish and opening["players"] == hist["players"], "seat mismatch")
    require(
        max(opening["stats"]["Score"]) == 1 and not opening["cities"],
        "need pre-settlement start",
    )
    require(not hist["stats"].get("CitiesLost"), "city losses need ownership intervals")
    require(
        all(initial[k] == final[k] for k in ("width", "height", "wrap")),
        "map dimensions differ",
    )
    matches = sum(a["t"] == b["t"] for a, b in zip(initial["plots"], final["plots"]))
    require(
        matches >= 0.98 * len(initial["plots"]), "start and finish terrain mismatch"
    )
    last = max(hist["stats"]["Score"])
    require(1 < last <= 5000 and hist["cities"], "no finished city history")
    cities = sorted(hist["cities"], key=lambda c: min(c["population"]))
    centers = {
        (s["city"], s["plot"])
        for s in final["sites"]
        if s["type"] == "DISTRICT_CITY_CENTER"
    }
    require(
        centers == {(c["id"], c["plot"]) for c in cities}, "city-center join mismatch"
    )
    tiles = [dict(p) for p in final["plots"]]
    items = set(hist["totals"].get("UnitsTrainedByType", {}))
    for c in cities:
        c["appeared"] = min(c["population"]) - 1
        require(c["founded"] in (None, c["appeared"]), "founding timeline mismatch")
        c["pop"] = c["population"][last]
        require(0 <= c["plot"] < len(tiles), "invalid city plot")
        point = tiles[c["plot"]]
        c.update(
            x=point["x"], y=point["y"], capital=c is cities[0], districts=[], wonders=[]
        )
        point.update(o=0, oc=c["id"])
        c["buildings"] = sorted(c["built"].get("BuildingsBuiltByType", {}))
        items.update(c["buildings"])
        items.update(c["built"].get("WondersBuiltByType", {}))
        for s in final["sites"]:
            if s["city"] != c["id"] or s["type"] == "DISTRICT_CITY_CENTER":
                continue
            p = tiles[s["plot"]]
            p.update(o=0, oc=c["id"])
            if s["type"] == "DISTRICT_WONDER":
                if s["complete"]:
                    c["wonders"].append(
                        {
                            "type": p["wonder_type"],
                            "plot": s["plot"],
                            "x": p["x"],
                            "y": p["y"],
                        }
                    )
                continue
            c["districts"].append(dict(s, x=p["x"], y=p["y"]))
    require(
        Counter(c["founded"] for c in cities if c["founded"])
        == Counter(hist["stats"].get("CitiesFounded", {})),
        "founding counts disagree",
    )
    geometry = {
        "wrap": initial["wrap"],
        "width": initial["width"],
        "height": initial["height"],
    }
    require(
        2 <= hist["players"] <= 64 and len(cities) <= 512,
        "unsupported seat or city count",
    )
    return {
        "religion_turn": next(
            (t for t, _ in hist["graphs"]["TOTALRELIGIONSFOUNDED"]), None
        ),
        "seat": dict(
            seat, local_player=0, players=hist["players"], walled=not initial["wrap"]
        ),
        "start": dict(geometry, plots=initial["plots"], turn=1),
        "end": dict(geometry, plots=tiles, turn=last),
        "cities": cities,
        "turns": frames(hist, cities),
        "items": sorted(items),
    }


def compile_probe(root, output):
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
        row = json.loads(line)
        for filename in row.get("filenames", []):
            if filename.endswith(".rlib"):
                libs[row["target"]["name"]] = Path(filename)
    deps = libs["serde_json"].parent
    subprocess.run(
        [
            "rustc",
            "--edition=2021",
            str(HERE / "probe.rs"),
            "-L",
            f"dependency={deps}",
            "--extern",
            f"serde_json={libs['serde_json']}",
            "--extern",
            f"civvis={libs['civvis']}",
            "-o",
            str(output),
        ],
        cwd=root,
        check=True,
    )


def run(probe, data):
    result = subprocess.run(
        [str(probe)],
        input=json.dumps(data),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=120,
    )
    record = json.loads(result.stdout)
    require(len(record["timeline"]) == len(data["turns"]), "incomplete timeline")
    require(
        len(record["found"]) == sum(bool(c["founded"]) for c in data["cities"]),
        "lost founding",
    )
    require(
        len(record["placements"]) == sum(len(c["districts"]) for c in data["cities"]),
        "unmapped district",
    )
    require(
        len(record["wonders"]) == sum(len(c["wonders"]) for c in data["cities"]),
        "unmapped wonder",
    )
    return record


def neighbors(board, index):
    """Civ VI odd-row offset coordinates. Do not wrap a walled map."""
    width = board["width"]
    y, x = divmod(index, width)
    for dy in (-1, 0, 1):
        for dx in (-1, 1) if not dy else ((y & 1) - 1, y & 1):
            xx = (x + dx) % width if board["wrap"] else x + dx
            if 0 <= xx < width and 0 <= y + dy < board["height"]:
                yield (y + dy) * width + xx


def compare_appeal(board, result):
    values, control = result["appeal"], result["without_biosphere"]
    plots = board["plots"]
    require(
        len(values) == len(plots) and (not control or len(control) == len(plots)),
        "missing appeal",
    )
    require(len(result["conservation"]) == len(plots), "missing Conservation control")
    comparisons, biosphere = [], []
    for i, p in enumerate(plots):
        # Unowned cells can have an uninitialized (zero) appeal cache. A
        # neighboring foreign district's type isn't in our local roster.
        if p.get("o") != 0 or p["t"] in ("TERRAIN_OCEAN", "TERRAIN_COAST"):
            continue
        ring = list(neighbors(board, i))
        if any(plots[j].get("placed") and plots[j].get("o") != 0 for j in ring):
            continue
        row = {
            "plot": i,
            "x": p["x"],
            "y": p["y"],
            "host": p["saved_appeal"],
            "model": values[i],
        }
        row["conservation"] = result["conservation"][i]
        row["feature"] = p.get("f")
        row["city"] = p.get("oc")
        comparisons.append(row)
        if not control:
            continue
        sources = [
            j for j in ring if plots[j].get("f") in ("FEATURE_MARSH", "FEATURE_JUNGLE")
        ]
        if len(sources) != 1 or p["t"].endswith("_MOUNTAIN"):
            continue
        j = sources[0]
        source = plots[j]
        biosphere.append(
            dict(
                row,
                without=control[i],
                neighbor=j,
                feature=source["f"],
                owner=source.get("saved_owner", -1),
            )
        )
    return comparisons, biosphere


def compare_scores(data, result):
    """Check full *changes* only at boundaries with observable inputs."""
    rows = []
    previous = None
    for observed, computed in zip(data["turns"], result["timeline"], strict=True):
        t = observed["turn"]
        require(t == computed["turn"], "score turn mismatch")
        row = {
            "turn": t,
            "host": observed["score"],
            "partial": computed["model"],
            "components": computed["parts"],
            "changes": observed["changes"],
        }
        if previous is None:
            row["skip"] = "initial observation"
        elif data["religion_turn"] and t > data["religion_turn"]:
            row["skip"] = "foreign religious followers unknown"
        elif observed["changes"]["DistrictsConstructed"]:
            row["skip"] = "district types not timestamped"
        elif observed["changes"]["BuildingsConstructed"]:
            row["skip"] = "construction counts include replacements and project markers"
        elif observed["cities"] != previous["cities"]:
            row["skip"] = "ownership changed"
        else:
            row.update(
                host_delta=row["host"] - rows[-1]["host"],
                model_delta=row["partial"] - rows[-1]["partial"],
            )
        previous = observed
        rows.append(row)
    return rows


def analyze(data, result):
    appeal, controls = compare_appeal(data["end"], result)
    # Only Woods present in both saves could be old growth. A forest
    # cleared then replanted between the two snapshots is indistinguishable.
    for row in appeal:
        if data["start"]["plots"][row["plot"]].get("f") != "FEATURE_FOREST":
            row["conservation"] = row["model"]
    scores = compare_scores(data, result)
    acquired = {c["id"] for c in data["cities"] if c["founded"] is None}
    inherited = {
        s["plot"]
        for c in data["cities"]
        if c["id"] in acquired
        for s in c["districts"] + c["wonders"]
    }
    for row in result["placements"] + result["wonders"]:
        row["acquired_city"] = row["plot"] in inherited
    return {
        "seat": data["seat"],
        "founded": result["found"],
        "acquired": len(acquired),
        "districts": result["placements"],
        "wonders": result["wonders"],
        "unmapped": sorted(set(result["unmapped"])),
        "score": scores,
        "appeal_count": len(appeal),
        "conservation_fixes": sum(
            r["host"] != r["model"] and r["host"] == r["conservation"] for r in appeal
        ),
        "conservation_breaks": sum(
            r["host"] == r["model"] and r["host"] != r["conservation"] for r in appeal
        ),
        "appeal_diffs": [r for r in appeal if r["host"] != r["model"]],
        "biosphere": controls,
    }


def report(records, revision):
    lines = [
        "# Game of the Month replay findings",
        "",
        f"CIVVIS `{revision}`",
        "",
        (
            "Only settlement orders are replayed as actions. District and wonder counts test "
            "recorded sites independently. Score checks compare changes between consecutive "
            "snapshots with no recorded building, district, religion or ownership change."
        ),
        "",
        "| Finish | Turns | Settlements accepted | District sites allowed | Wonder sites allowed | Score changes matched | Appeal matched |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in records:
        scores = [s for s in r["score"] if "skip" not in s]

        def ratio(rows, test):
            return f"{sum(test(x) for x in rows)}/{len(rows)}"

        lines.append(
            " | ".join(
                [
                    "| " + r["label"],
                    str(len(r["score"])),
                    ratio(r["founded"], lambda x: x["present"] and not x["error"]),
                    ratio(r["districts"], lambda x: x["legal"]),
                    ratio(r["wonders"], lambda x: x["legal"]),
                    ratio(scores, lambda x: x["model_delta"] == x["host_delta"]),
                    f"{r['appeal_count'] - len(r['appeal_diffs'])}/{r['appeal_count']} |",
                ]
            )
        )
    lines += [
        "",
        "## Biosphere ownership check",
        "",
        (
            "Only one adjacent rainforest or marsh is allowed in this comparison. "
            "The control removes Biosphere from the same reconstructed board. "
            "Coordinates use zero-based Civ VI offsets. Owner −1 means unowned."
        ),
        "",
    ]
    for r in records:
        if not r["biosphere"]:
            continue
        lines += [
            f"### {r['label']}",
            "",
            "| x,y | Feature plot | Owner | Host | CIVVIS | Without Biosphere |",
            "|---|---|---:|---:|---:|---:|",
        ]
        for b in r["biosphere"]:
            lines.append(
                "| {x},{y} | {feature} {neighbor} | {owner} | {host} | {model} | {without} |".format(
                    **b
                )
            )
        lines.append("")
    lines += [
        "## Other differences to investigate",
        "",
        (
            "An acquired city can keep a site the new owner could never place. "
            "Final terrain can also differ from terrain at placement. "
            "The JSON includes individual Appeal residuals, which can reflect missing "
            "governors, Great People, wood age or stale host values."
        ),
        "",
    ]
    for r in records:
        lines += [
            f"### {r['label']}",
            "",
            f"Start SHA-256 `{r['start']}`",
            "",
            f"Finish SHA-256 `{r['finish']}`",
            "",
        ]
        for f in r["founded"]:
            if f["error"] or not f["present"]:
                lines.append(
                    f"- Founding failed at plot {f['plot']} on turn {f['turn']}."
                )
        for site in r["districts"] + r["wonders"]:
            if not site["legal"]:
                caveat = " in an acquired city" if site["acquired_city"] else ""
                lines.append(
                    f"- {site['type']} refused at plot {site['plot']}{caveat}."
                )
        for s in r["score"]:
            if s.get("host_delta") != s.get("model_delta"):
                lines.append(
                    f"- Turn {s['turn']} score changed by {s['host_delta']:+} in the save and {s['model_delta']:+} in CIVVIS."
                )
        lines += [
            f"- Cities with no local founding order — {r['acquired']}.",
            f"- {len(r['appeal_diffs'])} Appeal values differ before attribution.",
            f"- Granting Conservation on persistent Woods resolves {r['conservation_fixes']} differences and introduces {r['conservation_breaks']}.",
            "",
        ]
    return "\n".join(lines) + "\n"


def digest(path):
    require(path.is_file() and path.stat().st_size <= 64 * 1024**2, "invalid save size")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pairs(folder):
    index = json.loads((HERE / "sources.json").read_text())
    files = {digest(f): f for f in folder.iterdir() if f.suffix.lower() == ".civ6save"}
    require(index and files, "no catalog or no Civ6Save files")

    def locate(entry):
        if entry["sha256"] not in files:
            raise ValueError(
                "missing or changed https://forums.civfanatics.com/attachments/"
                + entry["attachment"]
                + "/"
            )
        return files[entry["sha256"]]

    for game, config in index.items():
        for finish in config["finishes"]:
            yield (
                game + " / " + finish["attachment"].split(".")[-1],
                locate(config["start"]),
                locate(finish),
            )


def main():
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=HERE.parents[1], help="CIVVIS engine checkout"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--catalog", type=Path, help="directory containing the six pinned saves"
    )
    group.add_argument("--start", type=Path, help="turn-one Civ6Save")
    parser.add_argument(
        "--finish", type=Path, action="append", help="repeat for each submitted save"
    )
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    args = parser.parse_args()
    if bool(args.start) != bool(args.finish):
        parser.error("--start and --finish go together")
    root = args.root.resolve()
    require(not args.out.exists(), "choose a new output directory")
    cases = (
        list(pairs(args.catalog))
        if args.catalog
        else [(f"Local {i}", args.start, f) for i, f in enumerate(args.finish, 1)]
    )
    require(cases, "empty replay set")
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root):
        revision += " (dirty)"
    types = vocabulary(root)
    records = []
    with tempfile.TemporaryDirectory() as temp:
        probe = Path(temp) / "probe"
        compile_probe(root, probe)
        for label, start, finish in cases:
            data = prepare(load(start, types), load(finish, types))
            result = analyze(data, run(probe, data))
            records.append(
                dict(result, label=label, start=digest(start), finish=digest(finish))
            )
    text = report(records, revision)
    args.out.mkdir(parents=True)
    (args.out / "findings.md").write_text(text)
    (args.out / "replay.json").write_text(
        json.dumps({"revision": revision, "records": records}, indent=2) + "\n"
    )
    print(text)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        KeyError,
        IndexError,
        OSError,
        struct.error,
        zlib.error,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(f"replay failed: {exc}")
