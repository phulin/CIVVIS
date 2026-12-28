"""Exercise the GOTM reader with synthetic data and optionally the pinned saves."""

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "gotm"))
try:
    import replay
    import save
finally:
    sys.path.pop(0)


class GameOfTheMonth(unittest.TestCase):
    def test_map_boundary_and_rivers(self):
        payload = bytearray(struct.pack("<IiiiiBBII", 4, 8, 8, 90, -90, 1, 0, 6, 64))
        grass = "TERRAIN_GRASS"
        plot = bytearray(55)
        for offset in (16, 27, 33):
            struct.pack_into("<i", plot, offset, -1)
        struct.pack_into("<I", plot, 12, save.type_id(grass))
        struct.pack_into("<hBBB", plot, 40, -2, 1, 255, 0)
        payload.extend(plot * 64)
        payload.extend(struct.pack("<III", 1, 8, 8))
        vocab = {save.type_id(grass): grass}
        board = save.board(payload, vocab)
        last = board["plots"][-1]
        self.assertEqual(
            (last["x"], last["y"], last["rv"], last["saved_appeal"]), (7, 7, 5, -2)
        )
        self.assertNotIn("ap", last)
        with self.assertRaisesRegex(ValueError, "plot boundary"):
            save.board(payload[:-1] + b"X", vocab)
        with self.assertRaisesRegex(ValueError, "unknown t"):
            save.board(payload, {})

    def test_seams(self):
        board = {"width": 5, "height": 3, "wrap": True}
        self.assertEqual(set(replay.neighbors(board, 0)), {4, 1, 9, 5})
        self.assertEqual(set(replay.neighbors(board, 5)), {0, 1, 9, 6, 10, 11})
        board["wrap"] = False
        self.assertEqual(set(replay.neighbors(board, 0)), {1, 5})

    def test_ownership_control(self):
        plots = [
            {"x": i % 3, "y": i // 3, "t": "TERRAIN_GRASS", "saved_appeal": 1}
            for i in range(9)
        ]
        plots[4]["o"] = 0
        plots[5]["f"] = "FEATURE_MARSH"
        board = {"width": 3, "height": 3, "wrap": False, "plots": plots}
        result = {
            "appeal": [2] * 9,
            "without_biosphere": [1] * 9,
            "conservation": [2] * 9,
        }
        rows, control = replay.compare_appeal(board, result)
        self.assertEqual([r["plot"] for r in rows], [4])
        self.assertEqual((control[0]["owner"], control[0]["without"]), (-1, 1))
        plots[5]["saved_owner"] = 3
        self.assertEqual(replay.compare_appeal(board, result)[1][0]["owner"], 3)
        plots[3]["f"] = "FEATURE_JUNGLE"
        self.assertFalse(replay.compare_appeal(board, result)[1])
        plots[3]["placed"] = True
        self.assertEqual(replay.compare_appeal(board, result), ([], []))

    def test_score_windows_and_alignment(self):
        turns = [
            {
                "turn": t,
                "cities": 1,
                "score": 20 + t,
                "changes": {
                    "DistrictsConstructed": int(t == 2),
                    "BuildingsConstructed": 0,
                },
            }
            for t in range(1, 5)
        ]
        data = {"turns": turns, "religion_turn": 3}
        result = {
            "timeline": [{"turn": t, "model": 2 * t, "parts": []} for t in range(1, 5)]
        }
        rows = replay.compare_scores(data, result)
        self.assertEqual([row["turn"] for row in rows if "skip" in row], [1, 2, 4])
        self.assertEqual((rows[2]["host_delta"], rows[2]["model_delta"]), (1, 2))
        result["timeline"][0]["turn"] = 0
        with self.assertRaisesRegex(ValueError, "turn mismatch"):
            replay.compare_scores(data, result)

    def test_reject_unrelated_maps(self):
        first = {"players": 8, "cities": [], "stats": {"Score": {1: 0}}}
        board = {
            "width": 10,
            "height": 10,
            "wrap": True,
            "plots": [{"t": "TERRAIN_GRASS"}] * 100,
        }
        other = dict(board, plots=[{"t": "TERRAIN_DESERT"}] * 100)
        with self.assertRaisesRegex(ValueError, "terrain mismatch"):
            replay.prepare(({}, first, board), ({}, first, other))

    def test_catalog_rejects_substitutions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "start.Civ6Save"
            path.write_bytes(b"<html>")
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                list(replay.pairs(path.parent))
            with self.assertRaisesRegex(ValueError, "expected a Civ VI save"):
                save.game_core(path)

    @unittest.skipUnless(os.getenv("CIVVIS_GOTM_SAVES"), "requires local GOTM saves")
    def test_catalog_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results"
            subprocess.run(
                [
                    sys.executable,
                    str(HERE / "gotm/replay.py"),
                    "--catalog",
                    os.environ["CIVVIS_GOTM_SAVES"],
                    "--root",
                    os.getenv("CIVVIS_GOTM_ROOT", str(HERE.parent)),
                    "--out",
                    str(out),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            records = json.loads((out / "replay.json").read_text())["records"]
            self.assertEqual([len(r["score"]) for r in records], [133, 243, 221, 223])
            self.assertEqual(sum(len(r["founded"]) for r in records), 52)
            self.assertEqual(sum(len(r["districts"]) for r in records), 181)
            self.assertEqual(sum(len(r["wonders"]) for r in records), 30)
            self.assertEqual(
                sum("skip" not in s for r in records for s in r["score"]), 354
            )
            control = records[2]["biosphere"]
            self.assertEqual(len(control), 24)
            self.assertEqual(sum(v["owner"] == 0 for v in control), 14)
            self.assertIn("227 / 789666", (out / "findings.md").read_text())


if __name__ == "__main__":
    unittest.main()
