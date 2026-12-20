"""Section metrics use native closed material regions, not the display caps."""

from math import pi
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.section_measurement_panel import SectionMeasurementPanel, section_clipboard, section_headers, section_rows
from UI.model.section_analysis import SectionParameters, SectionPlane
from UI.model.section_measurement import SectionMeasure, measure_sections
from test_planar_patch_surface import _brep


def _cut(offset=0., *, flip=False):
    return SectionParameters(offset=offset, flip=flip).orient(SectionPlane.principal('XY'))


class NativeSectionMeasurementTest(unittest.TestCase):
    def test_annulus_has_exact_outer_and_inner_perimeters(self):
        ring = (cad.Cylinder(5., 8.) - cad.Cylinder(2., 9.)).solids()[0].moved(cad.Pos(4., -8., 2.))
        original = _brep(ring)
        data = measure_sections([(0, 'Tube', ring)], _cut(offset=3.))
        result = data.rows[0].measurements
        self.assertAlmostEqual(result.area_mm2, 21. * pi)
        self.assertAlmostEqual(result.perimeter_mm, 14. * pi)
        for actual, expected in zip(result.center_mm, (4., -8., 3.), strict=True):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual((result.islands, result.holes), (1, 1))
        self.assertEqual(data, measure_sections([(0, 'Tube', ring)], _cut(offset=3., flip=True)))
        self.assertEqual(_brep(ring), original)

    def test_union_exactly_removes_internal_seam_and_counts_overlap_once(self):
        left = cad.Box(4., 4., 4.).solids()[0]
        right = cad.Box(4., 4., 4.).solids()[0].moved(cad.Pos(2., 0., 0.))
        away = cad.Box(2., 1., 4.).solids()[0].moved(cad.Pos(20., 0., 0.))
        data = measure_sections([(0, 'A', left), (1, 'B', right), (2, 'Away', away)], _cut(), unite=True)
        self.assertEqual([round(x.measurements.area_mm2) for x in data.rows], [16, 16, 2])
        self.assertEqual([round(x.measurements.perimeter_mm) for x in data.rows], [16, 16, 6])
        self.assertAlmostEqual(data.union.area_mm2, 26.)
        self.assertAlmostEqual(data.union.perimeter_mm, 26.)
        self.assertAlmostEqual(data.union.center_mm[0], (24. + 2. * 20.) / 26.)
        self.assertEqual((data.union.islands, data.union.holes), (2, 0))

    def test_bounding_face_contact_and_empty_intersection_are_distinguished(self):
        source = cad.Box(4., 5., 6.).solids()[0]
        touching_face = measure_sections([(0, 'Part', source)], _cut(offset=3.)).rows[0].measurements
        self.assertAlmostEqual(touching_face.area_mm2, 20.)
        self.assertAlmostEqual(touching_face.perimeter_mm, 18.)
        empty = measure_sections([(0, 'Part', source)], _cut(offset=3.01), unite=True)
        self.assertEqual(empty.rows[0].measurements, SectionMeasure(0., 0., None, 0, 0))
        self.assertEqual(empty.union, empty.rows[0].measurements)
        sphere = cad.Sphere(6.).solids()[0]
        tangent = measure_sections([(0, 'Sphere', sphere)], _cut(offset=6.)).rows[0].measurements
        self.assertEqual(tangent.area_mm2, 0.)

    def test_oblique_moved_plane_returns_centroid_in_world_coordinates(self):
        basis = SectionPlane((11., -7., 8.), (1., 2., 3.), (0., -1., 1.))
        surface = SectionParameters(angle_x=15., angle_y=-35.).orient(basis)
        sphere = cad.Sphere(5.).moved(cad.Pos(11., -7., 8.)).solids()[0]
        result = measure_sections([(1, 'Moved', sphere)], surface).rows[0].measurements
        self.assertAlmostEqual(result.area_mm2, 25. * pi, places=5)
        self.assertAlmostEqual(result.perimeter_mm, 10. * pi, places=5)
        for actual, expected in zip(result.center_mm, basis.origin, strict=True):
            self.assertAlmostEqual(actual, expected, places=5)

    def test_refuses_duplicate_or_unavailable_bodies_before_measuring(self):
        solid = cad.Box(1., 1., 1.).solids()[0]
        with self.assertRaisesRegex(ValueError, 'once'):
            measure_sections([(0, 'A', solid), (0, 'A', solid)], _cut())
        with self.assertRaisesRegex(ValueError, '1–32'):
            measure_sections([(i, 'Repeated', solid) for i in range(33)], _cut())
        with self.assertRaisesRegex(ValueError, 'valid solid bodies'):
            measure_sections([(1, 'Surface', cad.Face.make_rect(2., 3.))], _cut())


class SectionMeasurementPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_clipboard_units_and_suspicious_user_label_are_independent(self):
        source = cad.Box(25.4, 25.4, 25.4).solids()[0]
        data = measure_sections([(0, '=label', source)], _cut(), unite=True)
        headers = section_headers('in', str)
        rows = section_rows(data, 'in', str)
        self.assertEqual(rows[0][:3], ('=label', '1', '4'))
        self.assertEqual(rows[-1][:3], ('Combined section', '1', '4'))
        self.assertIn("Area (in²)\tPerimeter (in)", section_clipboard(headers, rows))
        self.assertIn("'=label\t1\t4", section_clipboard(headers, rows))

    def test_invalidate_after_geometric_change_and_keep_non_geometric_preview_independent(self):
        source = cad.Box(4., 5., 6.).solids()[0]
        current = ('first', [(0, 'Body', source)], _cut())
        panel = SectionMeasurementPanel(lambda: current, 'mm')
        self.addCleanup(panel.close)
        panel.setChecked(True)
        self.assertTrue(panel.measure())
        self.assertEqual(panel.table.topLevelItem(0).text(1), '20')
        panel.copy_measurements()
        self.assertIn('Body\t20\t18', self.app.clipboard().text())
        current = ('first', [(0, 'Body', source)], _cut(flip=True))
        panel.source_changed()
        self.assertTrue(panel.copy.isEnabled())
        current = ('second', [(0, 'Body', source)], _cut(offset=20.))
        panel.source_changed()
        self.assertFalse(panel.copy.isEnabled())
        self.assertEqual(panel.table.topLevelItemCount(), 0)
        self.assertTrue(panel.measure())
        self.assertIn('does not enclose', panel.message.text())
