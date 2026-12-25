"""Equivalent split spline outlines must have invariant reported areas and lengths."""
import math
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import build123d as cad
from PySide6 import QtWidgets
from OCP.BRepTools import BRepTools
from scipy.special import ellipe

from test_exact_extruded_face_intersection import ellipse_hole
from test_spline_measure_properties import equivalent_solids, sole_body
from UI.main.content import LayoutManager
from UI.main.measure_dialog import MeasureDialog
from UI.main.shell_language import ShellLanguage
from UI.model.measure_geometry import geometry_quantities
from UI.model.measure_selection import MeasureTarget
from UI.model.measurement import measure_edges, measure_face, measure_model
from UI.model.surface_reporting import perpendicular_prism_face_area, reported_edge_length, reported_face_area

_ELLIPSE_LENGTH = 4 * 7. * ellipe(1. - (3. / 7.)**2)
_INNER_LENGTH = math.tau * .6
_CAP_AREA = math.pi * (3. * 7. - .6**2)
_TOTAL_AREA = 2 * (_ELLIPSE_LENGTH + _INNER_LENGTH + _CAP_AREA)


class ExactSurfaceReportingTest(TestCase):
    def test_one_piece_and_split_ellipse_side_have_the_same_analytic_area(self):
        before, after = equivalent_solids()
        for graph, side_count in ((before, 1), (after, 2)):
            with self.subTest(side_count=side_count):
                src = graph.to_data()
                body = sole_body(graph)
                sides = [face for face in body.faces() if face.geom_type == cad.GeomType.EXTRUSION]
                self.assertEqual(len(sides), side_count)
                areas = [perpendicular_prism_face_area(face) for face in sides]
                self.assertTrue(all(area is not None for area in areas))
                self.assertAlmostEqual(math.fsum(areas), 2 * _ELLIPSE_LENGTH, places=7)
                self.assertTrue(all(abs(measure_face(face)['area'] - area) <= 1.e-9
                                    for face, area in zip(sides, areas, strict=True)))
                self.assertAlmostEqual(measure_model(graph.latest_solid)['area'], _TOTAL_AREA, places=7)
                self.assertAlmostEqual(dict((row.key, row.value) for row in geometry_quantities(body))['area'],
                                       _TOTAL_AREA, places=7)
                self.assertEqual(graph.to_data(), src)

    def test_planar_annular_caps_report_true_area_and_native_perimeter_before_and_after(self):
        before, after = equivalent_solids()
        for graph, trimmed_edges in ((before, 1), (after, 2)):
            with self.subTest(trimmed_edges=trimmed_edges):
                body = sole_body(graph)
                caps = [face for face in body.faces() if face.geom_type == cad.GeomType.PLANE]
                self.assertEqual(len(caps), 2)
                for cap in caps:
                    self.assertEqual(len(cap.wires()), 2)
                    result = measure_face(cap)
                    self.assertAlmostEqual(result['area'], _CAP_AREA, places=7)
                    self.assertAlmostEqual(result['perimeter'], _ELLIPSE_LENGTH + _INNER_LENGTH, places=7)
                    rows = {row.key: row.value for row in geometry_quantities(cap)}
                    self.assertAlmostEqual(rows['loop_length'], _ELLIPSE_LENGTH + _INNER_LENGTH, places=7)
                    self.assertAlmostEqual(rows['area'], _CAP_AREA, places=7)
                    edges = [i for i, edge in enumerate(cap.edges()) if edge.geom_type != cad.GeomType.CIRCLE]
                    self.assertEqual(len(edges), trimmed_edges)
                    self.assertAlmostEqual(measure_edges(cap, edges)['length'], _ELLIPSE_LENGTH, places=7)
                    self.assertAlmostEqual(math.fsum(geometry_quantities(cap.edges()[i])[0].value for i in edges),
                                           _ELLIPSE_LENGTH, places=7)

    def test_does_not_apply_perpendicular_rectangle_product_to_oblique_or_holed_side(self):
        ellipse = cad.Edge.make_ellipse(5., 2.)
        oblique = cad.Face.extrude(ellipse, (2., .5, 3.))
        upright = cad.Face.extrude(ellipse, (0., 0., 3.))
        self.assertEqual(oblique.geom_type, cad.GeomType.EXTRUSION)
        self.assertAlmostEqual(perpendicular_prism_face_area(upright),
                               3 * reported_edge_length(ellipse), places=8)
        self.assertIsNone(perpendicular_prism_face_area(oblique))
        self.assertEqual(reported_face_area(oblique), oblique.area)
        open_ellipse = cad.Edge.make_ellipse(5., 2., start_angle=0., end_angle=155.)
        finite_side = cad.Face.extrude(open_ellipse, (0., 0., 3.))
        self.assertIsNotNone(perpendicular_prism_face_area(finite_side))
        u0, u1, v0, v1 = BRepTools.UVBounds_s(finite_side.wrapped)
        holed = ellipse_hole(finite_side, ((u0 + u1) / 2, (v0 + v1) / 2), .3, .22, .12)
        self.assertTrue(holed.is_valid)
        self.assertEqual(len(holed.wires()), 2)
        self.assertIsNone(perpendicular_prism_face_area(holed))
        self.assertEqual(reported_face_area(holed), holed.area)

    def test_translated_rational_side_and_slanted_profile_caps_hold_the_same_dimensions(self):
        _, graph = equivalent_solids()
        body = sole_body(graph)
        moved = body.translate((1.e6, -2.e6, 3.e6))
        self.assertAlmostEqual(measure_model(moved)['area'], _TOTAL_AREA, places=5)
        caps = [face for face in moved.faces() if face.geom_type == cad.GeomType.PLANE]
        self.assertTrue(caps and all(abs(reported_face_area(face) - _CAP_AREA) < 1.e-6 for face in caps))


class ExactSurfaceReportingDialogTest(TestCase):
    def test_body_and_face_rows_use_matching_area_units_without_remeshing_the_source(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, graph = equivalent_solids()
        body = sole_body(graph)
        manager = SimpleNamespace(current_part=graph.latest_solid, document_units='cm', parametric_graph=graph,
                                  selected_face_id=-1, selected_face_ids=set(), selected_edge_indices=set(),
                                  selected_vertices={}, project_selection=Mock(keys=Mock(return_value=set())),
                                  plotter=SimpleNamespace(actors={}))
        owner = SimpleNamespace(window=QtWidgets.QWidget(), action_manager=manager,
                                _direct_model_allowed=lambda: True, report_status=Mock(), _show_properties=Mock())
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        dialog = MeasureDialog(manager, owner.window)
        self.addCleanup(dialog.close)
        dialog.precision.setValue(6)
        snapshot = graph.to_data()
        dialog.targets = [MeasureTarget('body', 0, body), None]
        dialog.recompute()
        self.assertIn(f'{_TOTAL_AREA / 100:.6f} cm²', dialog._copy_text)
        self.assertIn(f'{2 * _CAP_AREA / 1000:.6f} cm³', dialog._copy_text)
        cap = next(face for face in body.faces() if face.geom_type == cad.GeomType.PLANE)
        with patch.object(manager, 'document_units', 'cm'):
            dialog.targets = [MeasureTarget('face', 0, cap), None]
            dialog.recompute()
            self.assertIn(f'{_CAP_AREA / 100:.6f} cm²', dialog._copy_text)
            self.assertIn(f'{(_ELLIPSE_LENGTH + _INNER_LENGTH) / 10:.6f} cm', dialog._copy_text)
        LayoutManager.show_body_properties(owner, index=0)
        _, fields = owner._show_properties.call_args.args
        self.assertTrue(any(f'{_TOTAL_AREA / 100:.4f} cm²' in field for field in fields))
        self.assertEqual(graph.to_data(), snapshot)
        self.assertIs(manager.current_part, graph.latest_solid)
