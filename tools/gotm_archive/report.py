"""Separate imported state, source consistency and independent model comparisons."""

import csv
from collections import Counter


def counts(row):
    m = row["model"]
    result = {
        "snapshots": row["observations"],
        "founding_events": m["founding_events"],
        "foundings": len(m["founded"]),
        "founding_failures": sum(
            bool(f["error"]) or not f["present"] for f in m["founded"]
        ),
    }
    for k in ("districts", "wonders"):
        sites = m[k]
        result[k] = len(sites)
        result[k + "_unmapped"] = len(m["untested_" + k])
        result[k + "_refused"] = sum(not s["legal"] for s in sites)
        result[k + "_refused_acquired"] = sum(
            not s["legal"] and s["acquired_city"] for s in sites
        )
        result[k + "_resolved_by_control"] = sum(
            bool(s.get("control", {}).get("legal")) for s in sites
        )
    eligible = [s for s in m["score"] if "skip" not in s]
    result.update(
        score=len(eligible),
        score_diffs=sum(s["model_delta"] != s["host_delta"] for s in eligible),
        appeal=m["appeal_count"],
        appeal_diffs=len(m["appeal_diffs"]),
        conservation_fixes=m["conservation_fixes"],
        conservation_breaks=m["conservation_breaks"],
    )
    return result


def write_csv(path, records):
    if not records:
        return
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=records[0])
        writer.writeheader()
        writer.writerows(records)


def summarize(out, rows, extras, index, meta):
    starts = dict(extras)
    finishes = {}
    for row in rows:
        if "start_state" in row:
            starts[row["start"]] = row["start_state"]
        if "finish_state" in row:
            finishes[row["finish"]] = row["finish_state"]
    tested = [r for r in rows if "model" in r]
    inventory = []
    for g in index.values():
        for k in ("starts", "finishes"):
            for i, digest in g[k].items():
                inventory.append(
                    {
                        "game": g["game"],
                        "role": k,
                        "attachment": i,
                        "available": bool(digest),
                        "mirror_checked": "fields"
                        in (starts if k == "starts" else finishes).get(i, {}),
                        "sha256": digest,
                    }
                )
    write_csv(out / "inventory.csv", inventory)
    write_csv(
        out / "submissions.csv",
        [
            {
                "game": r["game"],
                "bbg": r["bbg"],
                "start": r["start"],
                "finish": r["finish"],
                **counts(r),
            }
            for r in tested
        ],
    )
    lines = [
        "# GOTM archive audit",
        "",
        f"Engine `{meta['engine']}`",
        "",
        (
            f"{len(starts)} distinct opening files and {len(finishes)} report attachments reached the mirror audit. "
            f"{len(tested)} matched pairs from {len({r['game'] for r in tested})} events reached the model. "
            f"{sum(not v['available'] for v in inventory)} listed files were unavailable. "
            f"{sum(g['incomplete'] for g in index.values())} events have incomplete listings."
        ),
        "",
        "## Model checks",
        "",
        (
            "Every cell reports differences divided by eligible observations. Site checks use the final board. "
            "Acquired cities may have inherited sites. Scores compare changes on eligible turns only. "
            "The Appeal column includes every raw difference before controls."
        ),
        "",
        "| Group | Pairs | Turns | Foundings | Districts | Wonders | Score changes | Appeal |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for bbg, label in [(False, "No BBG detected"), (True, "BBG")]:
        group = [r for r in tested if r["bbg"] == bbg]
        n = Counter()
        for r in group:
            n.update(counts(r))
        lines.append(
            f"| {label} | {len(group)} | {n['snapshots']} | {n['founding_failures']}/{n['foundings']} | "
            f"{n['districts_refused']}/{n['districts']} | {n['wonders_refused']}/{n['wonders']} | "
            f"{n['score_diffs']}/{n['score']} | {n['appeal_diffs']}/{n['appeal']} |"
        )
    lines += [
        "",
        "## State read back after import",
        "",
        (
            "These tests compare supplied fields with what the engine retained. They do not establish how the state evolved. "
            "Count each distinct file once. Resource checks exclude types hidden by the reconstructed seat. "
            "The two river fields can flag the same plot."
        ),
        "",
        "| Field | Opening checks | Differences | Report checks | Differences |",
        "|---|---:|---:|---:|---:|",
    ]
    fields = sorted(
        {k for x in [*starts.values(), *finishes.values()] for k in x.get("fields", {})}
    )
    for k in fields:
        totals = [
            sum(x.get("fields", {}).get(k, {}).get(key, 0) for x in collection.values())
            for collection in [starts, finishes]
            for key in ["checked", "diffs"]
        ]
        lines.append("| " + k + " | " + " | ".join(map(str, totals)) + " |")
    lines += ["", "## Exceptions", ""]
    for r in rows:
        if r.get("error") or r.get("prediction_error"):
            lines.append(
                f"- Game {r['game']}, attachment {r['finish']} — {r.get('error') or r.get('prediction_error')}"
            )
    for key, value in extras.items():
        if "error" in value:
            lines.append(f"- Start {key} — {value['error']}")
    lines += [
        "",
        (
            "Each case file records excluded turns and unmapped labels. The crosscheck section compares two saved histories. "
            "Those histories have different update times and definitions. Disagreement there is not a simulator finding."
        ),
        "",
    ]
    (out / "findings.md").write_text("\n".join(lines))
