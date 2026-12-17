import json
import os
from pathlib import Path
import unittest

import numpy as np

from . import compact, fit, geometry, jis, precision, rules, variants, wada
from .wada_data import Reader, Vector, split
from .wada_runtime import KitProgram


class GeometryTests(unittest.TestCase):
    def test_medial_graph_reconstructs_hole_and_disconnected_dot(self):
        contours = [np.array([[80, 80], [300, 80], [300, 300], [80, 300]]),
                    np.array([[125, 125], [125, 255], [255, 255], [255, 125]]),
                    np.array([[325, 100], [345, 100], [345, 120], [325, 120]])]
        target = geometry.rasterize(contours, 448)
        graph = geometry.extract_medial(target)
        rebuilt = geometry.rebuild_mask(graph.drawing_paths, 448)
        self.assertEqual(geometry.topology(target), [2, 1])
        self.assertEqual(geometry.topology(rebuilt), [2, 1])
        self.assertGreater(float(geometry.compare_masks(target, rebuilt)["iou"]), 0.96)
        self.assertEqual(graph.to_json(), geometry.extract_medial(target).to_json())

    def test_pixel_graph_does_not_create_a_triangle_at_an_elbow(self):
        axis = np.array([[True, True], [True, False]])
        nodes, paths, _ = geometry.pixel_graph(axis)
        self.assertEqual(nodes, [(0, 1), (1, 0)])
        self.assertEqual(len(paths), 1)
        self.assertEqual(len(paths[0]), 3)

    def test_compact_paths_preserve_source_shape_topology(self):
        target = np.zeros((448, 448), dtype=bool)
        target[100:325, 100:325] = True
        target[130:295, 130:295] = False
        graph = geometry.extract_medial(target)
        simplified, _ = compact.compact_graph(graph, target, 0.01)
        self.assertEqual(geometry.topology(geometry.rebuild_mask(simplified.drawing_paths, 448)),
                         geometry.topology(geometry.rebuild_mask(graph.drawing_paths, 448)))
        chains = compact.walk_candidates(simplified)
        edges = [entry["edge"] for chain in chains for entry in chain["chain"]]
        self.assertEqual(sorted(edges), list(range(len(simplified.edges))))

    def test_vector_radius_uses_segment_distance_not_vertex_distance(self):
        contours = [np.array([[0., 0.], [100., 0.], [100., 60.], [0., 60.]]),
                    np.array([[40., 20.], [40., 40.], [60., 40.], [60., 20.]])]
        boundary = precision.BoundaryDistance(contours)
        locations = np.array([[25., 4.], [39., 27.], [98., 7.], [50., 10.], [50., 28.]])
        np.testing.assert_allclose(boundary.distance(locations), [4., 1., 2., 10., 8.])


class StudyTests(unittest.TestCase):
    def test_jis_catalog_distinguishes_code_points_and_reconciles_tadoru(self):
        catalog = jis.catalog()
        self.assertEqual(len(catalog["example_glyph_changes_2004"]), 168)
        self.assertEqual(len(catalog["separately_added_2004"]), 10)
        self.assertEqual(len(catalog["separately_restored_2000"]), 29)
        history = jis.index(catalog)
        self.assertEqual(history["辿"]["position"], "1-35-09")
        self.assertEqual(history["辿"]["source_printed_position"], "1-34-93")
        self.assertEqual(history["鷗"]["class"], "jis2000-separate-restoration")
        self.assertEqual(history["鴎"]["class"], "jis1997-disunified-base")
        self.assertEqual(history["屢"]["class"], "jis2004-example-change")
        self.assertEqual(history["屢"]["additional_history"][0]["class"], "jis2000-separate-restoration")

    def test_wada_normalization_discards_numeric_adjustments(self):
        source = "(setq 化 '(yoko にんべん (xscale 0.7 ひのじ) (xlimit 0 400)))"
        definition = wada.parse_sexpressions(source)[0][2][1]
        self.assertEqual(wada.structure_only(definition), ["yoko", "にんべん", "ひのじ"])
        with self.assertRaises(ValueError):
            wada.structure_only(["joint", "place"])

    def test_detached_dot_detector_distinguishes_one_from_two(self):
        contour = np.array([[38, 48], [67, 38], [106, 65], [100, 91], [73, 104], [40, 77]])
        mask = geometry.rasterize([contour], 448)
        self.assertEqual(variants.isolated_shinnyu_dots(mask)[0], 1)
        mask = geometry.rasterize([contour, contour + [-6, 73]], 448)
        self.assertEqual(variants.isolated_shinnyu_dots(mask)[0], 2)

    def test_lines_stay_joined_and_production_bounds_reject_folding(self):
        a = np.array([[0., 0.], [40., 50.]])
        b = np.array([[40., 50.], [100., 100.]])
        points = np.concatenate((a, b))
        part = fit.FitPart("test", [("tate", a), ("yoko", b)], points, np.zeros_like(points),
                           np.array([50., 50.]), np.array([100., 100.]), np.array([180., 180.]), np.array([100., 100.]))
        model, initial = fit.linear_model(part, "warp")
        initial[6:] = [5., -6., 7., -8.]
        self.assertTrue(rules.safe_field(initial))
        np.testing.assert_array_equal(model.transform(a, initial)[-1], model.transform(b, initial)[0])
        initial[6] = 110
        self.assertFalse(rules.safe_field(initial))


class WadaPythonTests(unittest.TestCase):
    def test_kit_data_reader_preserves_package_bytes_and_dotted_properties(self):
        source = "(にちへん #(1 0 0 1 0 0) (center . +0.2000000^+03) /1-64-03)".encode("euc_jp")
        record, = Reader(source).forms()
        (name, affine, center, code), end = split(record)
        self.assertEqual(name, "にちへん")
        self.assertIsInstance(affine, Vector)
        self.assertEqual(affine, [1, 0, 0, 1, 0, 0])
        self.assertEqual((center.head, center.tail), ("center", 200.0))
        self.assertEqual(code, "1-64-03")
        self.assertIsNone(end)
        self.assertEqual(list(Reader(b'"raw\xa4\xa2""end"').forms()), [b'raw\xa4\xa2"end'])

    def test_legacy_numeric_spellings_distinguish_unary_difference(self):
        frame = KitProgram().frame
        self.assertEqual(frame.call("difference", 3.0), 3.0)
        self.assertEqual(frame.call("-$", 3.0), -3.0)
        self.assertEqual(frame.call("/$", 3.0), 3.0)
        self.assertEqual(frame.call("quotient", -3, 2), -1)

    @unittest.skipUnless(os.environ.get("WADA_KIT_ROOT"), "requires the pinned font-kit checkout")
    def test_imports_old_parts_and_places_each_combination_family(self):
        baseline = Path(__file__).resolve().parents[1] / "takao_results" / "glyphs"
        characters = "林品国幽尼辻"
        glyphs, excluded = wada.extract(Path(os.environ["WADA_KIT_ROOT"]), characters, with_ink=True)
        self.assertEqual(excluded, {})
        self.assertEqual(set(glyphs), set(characters))
        for character, glyph in glyphs.items():
            with self.subTest(character=character):
                original = json.loads((baseline / f"u{ord(character):04x}.json").read_text(encoding="utf-8"))
                self.assertEqual(glyph.structure, original["structure"])
                for actual, expected, affine in zip(glyph.parts, original["legacy_parts"], glyph.placements, strict=True):
                    np.testing.assert_array_equal(actual.points.round(3), expected["control_points"])
                    np.testing.assert_array_equal(affine.round(3), expected["legacy_initial_affine"])
                    self.assertEqual(actual.elements, expected["elements"])
                    self.assertTrue(actual.ink)


if __name__ == "__main__":
    unittest.main()
