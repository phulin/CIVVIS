"""Tests for the GOTM archive reader and coverage accounting."""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "gotm_archive"))
try:
    import archive as audit
    import plots
    import series
finally:
    sys.path.pop(0)


class ArchiveTests(unittest.TestCase):
    def test_vector_disambiguation_and_boundaries(self):
        # Nonwrapping map, earlier decoy vector and a nonzero property payload.
        header = struct.pack("<IiiiiBB", 4, 8, 8, 90, -90, 0, 0)
        marker = struct.pack("<II", 6, 64)
        row = bytearray(55)
        struct.pack_into("<I", row, 12, 0xFAB4321)
        for i in [16, 27, 33]:
            struct.pack_into("<i", row, i, -1)
        row[42:45] = b"\xff\x00\xff"
        varied = row.copy()
        struct.pack_into("<I", varied, 51, 1)
        varied.extend(struct.pack("<I16xI", 1, 99))
        data = (
            header
            + marker
            + bytes(80)
            + marker
            + varied
            + row * 63
            + struct.pack("<III", 1, 8, 8)
        )
        names = {0xFAB4321: "TERRAIN_GRASS"}
        m = plots.read_map(data, names)
        self.assertFalse(m["wrap"])
        self.assertEqual(len(m["plots"]), 64)
        self.assertEqual(m["plots"][0]["rv"], 2)
        self.assertNotIn("ap", m["plots"][1])
        with self.assertRaises(ValueError):
            plots.read_map(data[:-1], names)

    def test_water_components(self):
        def line(board, i):
            for n in (i - 1, i + 1):
                if 0 <= n < len(board["plots"]):
                    yield n

        b = {"plots": [{"w": i != 9} for i in range(20)]}
        plots.identify_lakes(b, line)
        self.assertTrue(b["plots"][1]["lk"])
        self.assertFalse(b["plots"][10]["lk"])

    def test_wrap_edges(self):
        b = {"wrap": True, "width": 84, "height": 54}
        self.assertEqual(plots.edge_across(b, 755, 1), 672)
        self.assertEqual(plots.edge_across(b, 4283, 1), 4200)
        self.assertEqual(plots.edge_across(b, 84, 2), 1)
        self.assertEqual(plots.edge_across(b, 84, 4), 0)
        b["wrap"] = False
        self.assertIsNone(plots.edge_across(b, 755, 1))

    def test_city_loss_and_same_size_replacement(self):
        turns = [
            {"cities": len(r), "roster": r}
            for r in ([], [1], [1, 2], [1, 3], [3], [3, 4])
        ]
        self.assertEqual([len(b) for b in audit.intervals(turns, 2)], [3, 1, 2])

    def test_matching_rejects_unrelated_maps_and_settings(self):
        def seat(terrain, scores):
            return (
                {},
                {"cities": [], "players": 2, "stats": {"Score": scores}},
                {
                    "width": 10,
                    "height": 10,
                    "wrap": True,
                    "plots": [{"t": terrain, "w": False}] * 100,
                },
            )

        start = seat("grass", {196: 0})
        self.assertEqual(audit.matching(start, seat("grass", {196: 0, 197: 1})), 0)
        with self.assertRaisesRegex(ValueError, "different terrain"):
            audit.matching(start, seat("desert", {196: 0, 197: 1}))
        with self.assertRaisesRegex(ValueError, "different seats"):
            audit.matching(start, ({"leader": "different"}, *start[1:]))

    def test_comparison_keeps_missing_reported_values(self):
        h = {
            "graphs": {"SCOREPERTURN": [(1, 0.0), (2, 1.0)]},
            "stats": {"Score": {1: 0, 3: 3}},
        }
        r = series.crosscheck(h)["Score"]
        self.assertEqual(r["diffs"], [[2, None, 1], [3, 3, None]])

    def test_missing_save_not_counted_as_played(self):
        g = {
            "game": "10",
            "bbg": False,
            "starts": {"1": "hash"},
            "finishes": {"2": None, "3": "abc"},
        }
        self.assertEqual(
            audit.cases({"10": g}), [("10", False, {"1": "hash"}, "3", "abc")]
        )


if __name__ == "__main__":
    unittest.main()
