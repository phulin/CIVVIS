# Replaying Game of the Month saves

The harness links a small Rust probe to the selected CIVVIS checkout. It needs Python 3.10+, Git and the Rust toolchain used by that checkout. The Python reader uses the standard library.

## Run a game

Use a turn-one save before settlement and one or more later saves from the same game. Keep saves and results outside the repository. Choose a fresh output directory for every run.

```sh
python3 tools/gotm/replay.py --start ../saves/start.Civ6Save \
    --finish ../saves/finish.Civ6Save --out ../results
```

Repeat `--finish` to compare submissions. Pass `--root ../other-checkout` to build and run against a different CIVVIS revision. The default is the checkout containing this script. Cargo uses the locked CI profile with developer tools. First builds can take several minutes.

## Reproduce the four reference runs

Save these six CivFanatics attachments in one directory with the extension `.Civ6Save`. The catalog matches files by SHA-256 regardless of filename. [sources.json](sources.json) pins the hashes and forum thread identifiers.

| Game | Start | Submissions |
|---|---|---|
| [226](https://forums.civfanatics.com/threads/6otm226-announcement.704994/) | [Mali](https://forums.civfanatics.com/attachments/6otm226_mansa_musa-civ6save.782811/) | [785748](https://forums.civfanatics.com/attachments/r6otm226-civ6save.785748/) and [785829](https://forums.civfanatics.com/attachments/6otm226_culture-civ6save.785829/) |
| [227](https://forums.civfanatics.com/threads/6otm227-announcement.705330/) | [Gaul](https://forums.civfanatics.com/attachments/6otm227_ambiorix_science-civ6save.786068/) | [789666](https://forums.civfanatics.com/attachments/r6otm227-civ6save.789666/) and [786548](https://forums.civfanatics.com/attachments/quicksave-civ6save.786548/) |

```sh
python3 tools/gotm/replay.py --catalog ../saves --out ../results
python3 tools/test_gotm.py
CIVVIS_GOTM_SAVES=../saves python3 tools/test_gotm.py
```

The last command enables the full replay test. Set `CIVVIS_GOTM_ROOT` to direct that test to a separate engine checkout. The other tests use synthetic data.

## What the harness can check

These Gathering Storm saves contain summary histories and board snapshots. They do not contain a complete ordered move log. The harness assumes the human controls seat zero and supports the binary layouts in the catalog. It rejects incompatible maps, incomplete joins and histories with recorded city losses. A terrain match is a sanity check for local pairs. Only the catalog verifies exact file identity.

* Replay local founding events in order on the opening map. Spawn a Settler at each recorded site and apply the actual founding action. Restore the recorded city after any refusal. Insert acquired cities when they first appear. Unit movement, opponent actions and intermediate terrain changes are outside this check.
* Test district sites on the final map with districts and wonders removed. Test completed wonder sites with districts present, wonders removed and research and religion prerequisites supplied. A recorded site may have changed hands. The district count includes unfinished foundations.
* Recompute score components from summary counts. The probe uses placeholder names for anonymous counts. Compare only consecutive changes with stable ownership and no new district or building, stopping after the religion founding boundary. The partial score omits information such as foreign followers. Each excluded turn has a reason.
* Compare saved Appeal with CIVVIS on local land away from neighboring foreign districts. Never supply saved Appeal as an override. Remove Biosphere for one control. Separately grant Conservation and compare only Woods present at both endpoints. Neither the civic history nor intermediate clearing and replanting can be recovered here.

`findings.md` summarizes each submission and lists the Biosphere comparisons. `replay.json` records the revision, file hashes, sites, score timeline, Appeal differences and unmapped production labels. Coordinates are zero-based, with plot index equal to row times width plus column. See [the issue draft](ISSUE.md) for the initial investigation.
