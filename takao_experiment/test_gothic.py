import unittest

import numpy as np
import shapely

from .gothic_font import part_rings, signed_area, transform_axes
from .gothic_parts import gothic_path, medial_strokes
from .gothic_shapes import AxisIndex, corner_rounding, expanded_paths, stroke_mask
from .mincho_outline import important_topology


class GothicTests(unittest.TestCase):
    def test_expansion_changes_corners_and_keeps_the_same_counter(self):
        path = np.array([[100.,100.,12.],[280.,100.,12.],[280.,280.,12.],
                         [100.,280.,12.],[100.,100.,12.]])
        square, rounded = (stroke_mask([path],224,rounded=state) for state in (False,True))
        self.assertTrue(np.any(square!=rounded))
        self.assertEqual(important_topology(square),(1,1))
        self.assertEqual(important_topology(rounded),(1,1))
        outer,inner = part_rings([path],False)
        self.assertGreater(signed_area(outer),0)
        self.assertLess(signed_area(inner),0)

    def test_isolated_round_corners_and_blank_frame(self):
        path = np.array([[80.,181.,13.],[292.,181.,13.]])
        square = stroke_mask([path],224)
        round_cap = stroke_mask([path],224,rounded=True)
        self.assertGreater(square.sum(),round_cap.sum())
        self.assertEqual(important_topology(round_cap),(1,0))
        self.assertLess(corner_rounding(square,4).sum(),square.sum())
        np.testing.assert_allclose(transform_axes(transform_axes([path],(.8,np.array([30,12]))),
                                                  (.8,np.array([30,12])),inverse=True)[0],path)

    def test_component_rules_preserve_a_linked_endpoint_when_straightening(self):
        result = gothic_path('yoko',np.array([[10.,50.],[100.,52.]]),(True,False),11.)
        np.testing.assert_array_equal(result,[[10,50],[100,50]])

    def test_shared_endpoint_moves_together_after_alignment(self):
        traces = [np.array([[20.,40.,8.],[54.,40.,8.]]),np.array([[54.,40.,8.],[54.,72.,8.]])]
        targets = [np.array([[20.,42.,8.],[55.,42.,8.]]), np.array([[56.,39.,8.],[56.,71.,8.]])]
        paths, support = AxisIndex(targets).move(traces,limit=4.,fraction=.9,reach=9.,pin_ends=False)
        np.testing.assert_allclose(paths[0][-1],paths[1][0])
        self.assertEqual([len(path) for path in paths],[2,2])
        self.assertGreater(support,.8)

    def test_two_starts_form_the_same_join_as_a_continuous_stroke(self):
        first = np.array([[100.,100.,10.],[115.,170.,10.]])
        second = np.array([[100.,100.,10.],[170.,118.,10.]])
        continuous = np.vstack((first[::-1],second[1:]))
        close_to_join = shapely.box(77,77,123,123)
        for rounded in (False,True):
            expected = shapely.union_all(list(expanded_paths([continuous],rounded))).intersection(close_to_join)
            for parts in ([first,second],[first[::-1],second]):
                actual = shapely.union_all(list(expanded_paths(parts,rounded))).intersection(close_to_join)
                self.assertLess(expected.symmetric_difference(actual).area,1e-5)

    def test_t_junction_is_not_a_free_end(self):
        bar = np.array([[70.,110.,10.],[180.,110.,10.]])
        stem = np.array([[120.,108.,15.],[120.,175.,15.]])
        for rounded in (False,True):
            result = shapely.union_all(list(expanded_paths([bar,stem],rounded)))
            self.assertGreaterEqual(result.bounds[1],100.)
            self.assertTrue(result.contains(shapely.Point(120,109)))

    def test_medial_spur_cleanup_keeps_detached_dots(self):
        # A star-shaped dot is disconnected from the horizontal stroke.
        nodes = [{'degree':1,'xyr':[10,20,8]}, {'degree':1,'xyr':[60,20,8]},
                 {'degree':3,'xyr':[20,40,6]}, {'degree':1,'xyr':[16,42,1]},
                 {'degree':1,'xyr':[24,42,1]}, {'degree':1,'xyr':[20,36,1]}]
        pairs = [(0,1),(2,3),(2,4),(2,5)]
        edges = [{'nodes':[left,right],'samples':[nodes[left]['xyr'],nodes[right]['xyr']]} for left,right in pairs]
        paths, discarded = medial_strokes({'nodes':nodes,'edges':edges})
        self.assertEqual(discarded,3)
        self.assertEqual(len(paths),2)
        np.testing.assert_array_equal(paths[-1],[[20,40,6]])


if __name__=='__main__':
    unittest.main()
