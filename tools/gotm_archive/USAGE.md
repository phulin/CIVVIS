# Audit Game of the Month submissions

Use the replay harness from PR #2 at `8b3f0051ce5daf674fdfba2d0ab5d6722b57a372` or a compatible checkout. Python 3.10+, Cargo and rustc are required. The audit runs offline. Use a trusted local checkout for the probe, which is compiled and executed.

```sh
python3 tools/gotm_archive/archive.py --root ../engine \
  --harness ../replay/tools/gotm --inventory ../inventory.json \
  --saves ../saves --out ../audit --jobs 4
python3 tools/test_gotm_archive.py
```

The default engine and harness locations are the current project and its `tools/gotm` directory. Use a fresh output path. Save files are named by numeric CivFanatics attachment ID with the extension `.Civ6Save`. Each inventory key names an event. Its value has a string `game`, boolean `bbg` and `incomplete` flags, and two objects `starts` and `finishes`. Each maps numeric attachment IDs written as strings to SHA-256 digests or null for unavailable files. The audit checks every digest before parsing. A missing file with a recorded digest fails that case. A null digest is counted as unavailable. The report package includes the inventory from the run. No saves are committed.

## Reading the results

* `findings.md` gives the coverage and differences. `inventory.csv` distinguishes unavailable attachments from checked ones. `submissions.csv` lists counts for each matched submission. The per-file JSON includes every score comparison and skip, all site checks and Appeal differences, and up to eight examples per imported field. Compare all differences before interpreting the controls.
* `start_state` and `finish_state` compare the input to what CIVVIS retained. The mirror projects the human seat. Other players' complete cities, armies, fog, deals, policies, beliefs, governors, trade routes and ongoing production are unavailable here. Some resources are hidden without the name of their reveal technology. Palace location is handled separately by the game. Unknowns and unmapped labels are listed. The first surviving city is used as capital when setting up the probe. Population defaults to one where no final reading exists and is then excluded from the population comparison.
* `model` tests recorded founding actions and selected rules. The score probe uses anonymous technology and civic counts. City losses split the timeline and ownership changes invalidate the corresponding score delta. The probe replays founding after a loss using the seats present on that turn. It cannot recover every unit movement or intervening terrain change. The start and end must agree on the seat and geometry. The terrain check allows inundation but requires at least 90% agreement overall and 97% on land that stayed land.
* The lake inference uses the [reported nine-tile water area limit](https://forums.civfanatics.com/threads/building-districts-on-water-tiles.621209/). The mirror reads adjacent coast and river flags independently. River controls shift the whole board across the wrap seam. Site controls change a single prerequisite on the final board and preserve the original refusal. A successful control establishes sensitivity to that condition. It cannot date construction or prove the earlier existence of a Camp.
* `crosscheck` compares two saved histories, which can use different update boundaries or count different events. These rows do not measure simulation accuracy. Header mode labels and the BBG marker help separate cohorts. No BBG marker does not establish the absence of other mods or optional modes.
