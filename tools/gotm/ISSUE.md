# Biosphere grants +1 Appeal from adjacent rainforest or marsh outside the owner's territory

On CIVVIS `df8fdb0a055ab08f836f587701c6799465a8406f`, the [Game of the Month 227](https://forums.civfanatics.com/threads/6otm227-announcement.705330/) [turn 221 Gaul save](https://forums.civfanatics.com/attachments/r6otm227-civ6save.789666/) has ten owned land plots where the model gives one more Appeal than Civilization VI saved. All ten touch a single rainforest or marsh outside Gaul. The discrepancy disappears on all ten when the probe removes only Biosphere.

## Reproduction

1. Use the [Gaul start](https://forums.civfanatics.com/attachments/6otm227_ambiorix_science-civ6save.786068/) and finish 789666 from the [submissions thread](https://forums.civfanatics.com/threads/6otm227-after-actions-report-aar.705337/). The finish SHA-256 is `7ca388ed0f0beffc838a3a1211a3ffed2fc84d49d856bc1731df41cccaad68ab`.
2. Run `python3 tools/gotm/replay.py --start ../saves/start.Civ6Save --finish ../saves/finish.Civ6Save --out ../gaul` with the harness and the engine revision above. The map is 84 × 54, Gathering Storm, Deity, standard speed. Player 0 owns Biosphere on plot 3291.
3. Inspect the Biosphere table. It restricts the comparison to owned non-mountain land with exactly one neighboring rainforest or marsh and no adjacent foreign district. The saved plot cache supplies the reference values. The probe computes both model readings independently.

| Target x,y | Neighbor plot | Neighbor owner | Saved | CIVVIS | Without Biosphere |
|---|---|---|---:|---:|---:|
| 25,34 | 2796 rainforest | unowned | 1 | 2 | 1 |
| 23,40 | 3467 marsh | unowned | 1 | 2 | 1 |
| 75,24 | 2090 rainforest | player 3 | −3 | −2 | −3 |
| 64,33 | 2837 rainforest | player 0 | 1 | 1 | 0 |

All 14 targets beside Gaul's own qualifying features match with Biosphere and fall one point short without it. All 10 targets beside other features exceed the saved value by one with Biosphere. Five are beside rainforest and five beside marsh. Several targets share a feature.

## Likely cause and regression test

In `src/game/city/parks.rs` lines 248–253, the target plot's owner supplies the empire wonder bonus. In `add_neighbor_appeal` lines 192–193, either qualifying feature adds that bonus without checking the feature's owner. The shipped `DLC/Byzantium_Gaul/Data/Byzantium_Gaul_Buildings.xml` defines `BIOSPHERE_ADJUST_APPEAL_RAINFOREST` and `BIOSPHERE_ADJUST_APPEAL_MARSH` using `MODIFIER_PLAYER_CITIES_ADJUST_FEATURE_APPEAL_MODIFIER`.

Test an owned target and vary only the source tile's owner between the same city, another friendly city, a foreign city and no owner. Expect the extra point only for friendly sources. Repeat for both features and without Biosphere. Confirm against a live Appeal reading before generalizing to foreign targets. This comparison uses the save's cached values.

---

## Triage notes for the submitter

The following differences have weaker evidence. Keep them separate from the Biosphere report.

* **Campus at plot 2759, Gaul 789666.** The center at 2675 first appears on turn 146 with no local founding record. Gaul cannot place this adjacent Campus. The final map contains 13 Campuses and the local build history counts 12. An inherited district explains the refusal.
* **Score on turns 242–243, [Mali 785829](https://forums.civfanatics.com/threads/6otm226-after-actions-report-aar.705153/).** The save adds 0 then 4, while the model adds 4 then 0. The two-turn totals agree. Check the timing of the summary update before changing scoring.
* **Remaining Appeal.** Of 84 raw differences across the four saves, the Biosphere control isolates 10. Granting Conservation on Woods present at both endpoints resolves 17 in Mali 785829, 6 in Gaul 789666 and 15 in Gaul 786548. It also introduces one difference in Mali 785829. Wood age and civic acquisition are unverified. Three Mali 785748 differences border Hagia Sophia on the final turn. In Gaul 786548, 21 plots in city 655369 are two points low. Check city-specific effects and cache timing with intermediate saves.
* **Older engine comparison.** The fork based on `e6b1b01f94` reproduces the same 24 Biosphere comparisons. It has four extra Appeal mismatches on pillaged plots 2707 and 2875 in Mali 785829 and 3085 and 3169 in Gaul 789666. Upstream already subtracts one on the pillaged tile itself and handles the old-growth Woods bonus. Exclude these version differences from the issue.
