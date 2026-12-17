import unittest

import numpy as np

from .mincho_fit import PartMasks, fit_components, place
from .mincho_outline import CHECK_GRID, Curves, Outline, contour_weight, important_topology
from .mincho_verify import compare


class MinchoFontTests(unittest.TestCase):
    def test_moving_outline_changes_weight_without_closing_a_counter(self):
        points = np.array([[100,110],[100,720],[680,720],[680,110],
                           [175,180],[600,180],[600,650],[175,650]],dtype=float)
        outline = Outline(points,[3,7],np.ones(8,dtype=np.uint8),880,.4)
        curves = Curves(outline)
        source = curves.raster(points,CHECK_GRID)
        topology = important_topology(source)
        light, light_scale, light_area = contour_weight(outline,curves,points,source,topology,"Light")
        bold, bold_scale, bold_area = contour_weight(outline,curves,points,source,topology,"SemiBold")
        self.assertEqual(topology,(1,1))
        self.assertGreater(light_scale,0)
        self.assertGreater(bold_scale,0)
        self.assertLess(light_area,1)
        self.assertGreater(bold_area,1)
        self.assertEqual(important_topology(curves.raster(light,CHECK_GRID)),topology)
        self.assertEqual(important_topology(curves.raster(bold,CHECK_GRID)),topology)

    def test_quadratic_control_flags_stay_present(self):
        points = np.array([[130,320],[130,650],[450,650],[770,650],[770,320],
                           [770,40],[450,40],[130,40]],dtype=float)
        flags = np.array([1,0,1,0,1,0,1,0],dtype=np.uint8)
        outline = Outline(points,[7],flags,850,.4)
        curves = Curves(outline)
        self.assertEqual(important_topology(curves.raster(points,CHECK_GRID)),(1,0))
        self.assertEqual(list(outline.glyph(points).flags),flags.tolist())

    def test_affine_registration_uses_the_two_observed_slots(self):
        left = np.ones((28,18),dtype=bool)
        left[5:-5,4:-4] = False
        right = np.ones((13,25),dtype=bool)
        right[4:9,:16] = False
        parts = PartMasks({"left":left,"right":right})
        tree = {"op":"left-right","children":[{"ref":"left"},{"ref":"right"}]}
        target = place(left,(13,19,48,94)) | place(right,(51,29,100,70))
        fit = fit_components(tree,parts,target,{})
        self.assertGreater(fit.affine_iou,fit.baseline_iou)
        self.assertGreater(fit.shaped_iou,.85)

    def test_visible_check_respects_the_drawing_origin(self):
        square = np.ones((4,4),dtype=bool)
        self.assertEqual(compare((square,(1,2)),(square,(1,2))),1.)
        self.assertEqual(compare((square,(1,2)),(square,(2,2))),.6)


if __name__ == "__main__":
    unittest.main()
