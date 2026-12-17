import tempfile
import unittest
from pathlib import Path

import numpy as np

from .kanji_complete import normalized_geometry
from .kanji_ids import StructureSources, parse_ids
from .kanji_inventory import ideographs, supplemental_symbols
from .kanji_library import check_graph, references
from .kanji_partition import axis_split, crossing_components, single_stroke_region


class KanjiCompletionTests(unittest.TestCase):
    def test_cmap_includes_compatibility_and_supplementary_code_points(self):
        chars = "〇〆⿰⺅一﨑𠮟あ"
        self.assertEqual(ideographs(dict.fromkeys(map(ord, chars))), ["〇", "一", "﨑", "𠮟"])

    def test_legacy_numeric_keys_are_supplemental_jis(self):
        symbols = supplemental_symbols()
        self.assertEqual(symbols["丂"], "1-16-01")
        self.assertEqual(symbols["踧"], "1-64-03")
        self.assertEqual(symbols["鷗"], "1-76-31")
        self.assertNotIn("亜", symbols)

    def test_ids_preserves_placeholder_boundaries_and_japanese_source_selection(self):
        self.assertEqual(parse_ids("⿱⿰亻{43}&CDP-8BAB;"), ("⿱", ("⿰", "亻", "{43}"), "&CDP-8BAB;"))
        self.assertIsNone(parse_ids("⿰口"))
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            cjkvi = directory / "cjkvi"
            babel = directory / "babel"
            cjkvi.write_text("", encoding="utf-8")
            babel.write_text("U+5DFD\t巽\t^⿱⿰巳巳共$(G[J])\t^⿱⿰己己共$(J)\n", encoding="utf-8")
            selected, other = StructureSources(babel, cjkvi, None).candidates("巽")
        self.assertEqual(selected.tree, ("⿱", ("⿰", "己", "己"), "共"))
        self.assertEqual(other.source, "BabelStone")

    def test_axis_split_uses_a_gap_without_losing_ink(self):
        mask = np.zeros((56, 69), dtype=bool)
        mask[5:47, 0:18] = True
        mask[0:56, 33:69] = True
        split = axis_split(mask, 1, [None, None])
        self.assertEqual(split.method, "axis-gap")
        self.assertEqual([m.sum() for m in split.masks], [42 * 18, 56 * 36])

    def test_upper_overlay_keeps_detached_marks_separate_from_body(self):
        mask = np.zeros((80, 90), dtype=bool)
        mask[:, 43:48] = True
        mask[44:50, :] = True
        mask[15:26, 21:26] = True
        mask[15:26, 65:70] = True
        split = crossing_components(mask, ("⿻", "𠂌", "丷"), None)
        self.assertEqual(split.method, "upper-overlaid-marks")
        self.assertEqual(split.masks[1].sum(), 110)
        self.assertEqual(sum(tile.sum() for tile in split.masks), mask.sum())

    def test_one_stroke_component_discards_detached_ink(self):
        mask = np.zeros((37, 43), dtype=bool)
        mask[4:8, 6:26] = True
        mask[4:23, 22:26] = True
        mask[23:26, 17:26] = True
        mask[25:34, 30:38] = True
        _, selected = single_stroke_region(mask, "𠃌")
        self.assertEqual(selected.sum(), mask[:, :28].sum())

    def test_component_graph_is_valid_and_recipe_rejects_placement(self):
        graph, _ = normalized_geometry(np.ones((18, 12), dtype=bool))
        check_graph(graph)
        self.assertEqual(list(references({"op": "interlock-top-bottom", "children": [
            {"ref": "wada:口"}, {"ref": "crop:{43}"}]})), ["wada:口", "crop:{43}"])
        with self.assertRaises(ValueError):
            list(references({"ref": "wada:口", "offset": [10, 0]}))


if __name__ == "__main__":
    unittest.main()
