"""The reviewed seam and metrics trace native geometry, not visible triangulation."""

import math
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.split_projected_spline_dialog import SEAM_PREVIEW, shared_seam_preview
from UI.model.split_projected_spline import projected_split_metrics, split_projected_spline_regions
from UI.model.surface_body import SurfaceBody
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_offset_holes import offset_holes
from test_polygonal_spline_range import boxed_surface
import test_split_projected_spline_dialog as split_fixture
from test_trim_polynomial_spline_conic import profile
from test_trim_polynomial_spline_conic_dialog import fixture
from test_trim_polynomial_spline_polygon import integrated_area


class SharedTrimMeasurements(unittest.TestCase):
    def test_native_area_and_exact_seam_count_exclude_original_internal_trims(self):
        source = SurfaceBody(offset_holes(bspline=True))
        inside_circle = profile(x=4.0, y=2.3, major=.29, minor=.23)
        inside_rectangle = rectangle(5.85, 3.2, 6.65, 3.8)
        picks = ((('c', 'circle'), inside_circle), (('r', 'rect'), inside_rectangle))
        body = split_projected_spline_regions(source, picks, preserve_holes=True)
        report = projected_split_metrics(body)
        expected_boundary = tuple(piece.outer_wire().length for _ref, piece in body.regions)
        self.assertEqual([region.reference for region in report.regions], [('c', 'circle'), ('r', 'rect')])
        self.assertAlmostEqual(report.total_seam_mm, sum(expected_boundary), places=8)
        self.assertAlmostEqual(report.total_area_mm2, integrated_area(source.face), places=6)
        edges_in_stock = sum(wire.length for wire in source.face.inner_wires())
        self.assertGreater(edges_in_stock, 0.)
        self.assertNotAlmostEqual(report.total_seam_mm, edges_in_stock+sum(expected_boundary), places=6)
        polydata = shared_seam_preview(body)
        self.assertEqual(polydata.n_lines, sum(len(piece.outer_wire().edges()) for _ref, piece in body.regions))
        self.assertFalse(polydata.n_verts)

    def test_exact_metrics_preserved_on_rotated_face_and_invalid_unpaired_body_rejected(self):
        source = SurfaceBody(boxed_surface(True))
        tool = profile(x=4., y=4., major=.8, minor=.45)
        picks = ((('sketch', 'profile'), tool),)
        baseline = split_projected_spline_regions(source, picks)
        placement = cad.Location((21., -19., 8.), (32., 21., -57.))
        placed = split_projected_spline_regions(SurfaceBody(-source.face.moved(placement)),
                                               ((picks[0][0], tool.moved(placement)),))
        area = projected_split_metrics(baseline)
        moved = projected_split_metrics(placed)
        self.assertAlmostEqual(area.total_seam_mm, moved.total_seam_mm, places=8)
        self.assertAlmostEqual(area.outside_mm2, moved.outside_mm2, places=8)
        self.assertAlmostEqual(area.regions[0].area_mm2, moved.regions[0].area_mm2, places=8)
        self.assertTrue(math.isfinite(area.total_area_mm2))
        with self.assertRaisesRegex(ValueError, 'exact complementary'):
            projected_split_metrics(source)


class SharedTrimReviewDialogTest(unittest.TestCase):
    install = split_fixture.ProjectedSplineSplitDialogTest.install
    select = staticmethod(split_fixture.ProjectedSplineSplitDialogTest.select)

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_review_uses_document_units_and_optional_nonpickable_seam(self):
        graph, source, clip = fixture()
        owner = self.install(graph)
        owner.action_manager.document_units = 'in'
        self.select(owner, clip)
        source_actor = owner.surface_body_scene.actors[source.id]

        def inspect(dialog):
            report = projected_split_metrics(dialog.body)
            self.assertIsNotNone(dialog.candidate)
            self.assertEqual(dialog.measurement.text(),
                             f'Split area: {report.total_area_mm2/25.4**2:.4g} in² · Shared trim: {report.total_seam_mm/25.4:.4g} in')
            self.assertFalse(source_actor.GetVisibility())
            details = dialog.measurement.toolTip()
            self.assertIn(f'Outside: {report.outside_mm2/25.4**2:.4g} in²', details)
            self.assertIn(f'{clip.name}: {report.regions[0].area_mm2/25.4**2:.4g} in²', details)
            self.assertIn(f'shared trim {report.regions[0].seam_mm/25.4:.4g} in', details)
            self.assertNotIn(SEAM_PREVIEW, owner.plotter.actors)
            dialog.seam_visibility.setChecked(True)
            actor = owner.plotter.actors[SEAM_PREVIEW]
            self.assertFalse(actor.GetPickable())
            self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(), 1)
            self.assertFalse(source_actor.GetVisibility())
            dialog.seam_visibility.setChecked(False)
            self.assertNotIn(SEAM_PREVIEW, owner.plotter.actors)
            dialog.seam_visibility.setChecked(True)
            dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = inspect
        self.assertFalse(owner.open_projected_spline_split(surface_id=source.id))
        self.assertTrue(source_actor.GetVisibility())
        self.assertNotIn(SEAM_PREVIEW, owner.plotter.actors)
        self.assertIs(owner.action_manager.parametric_graph, graph)

    def test_invalid_preview_clears_old_metrics_and_does_not_leave_stale_seam(self):
        graph, source, valid, _replacement, outside = split_fixture.two_options()
        owner = self.install(graph)
        self.select(owner, valid)
        owner.exec_viewport_tool = lambda dialog: (dialog.accept(), dialog.result())[1]
        self.assertTrue(owner.open_projected_spline_split(surface_id=source.id))
        built = owner.action_manager.parametric_graph
        outer = built.features[-2]
        self.select(owner, outside)

        def edit(dialog):
            self.assertTrue(dialog.measurement.text())
            dialog.seam_visibility.setChecked(True)
            self.assertIn(SEAM_PREVIEW, owner.plotter.actors)
            dialog.profile.setCurrentIndex(1)
            self.assertFalse(dialog.measurement.text())
            self.assertFalse(dialog.measurement.toolTip())
            self.assertFalse(dialog.seam_visibility.isEnabled())
            self.assertNotIn(SEAM_PREVIEW, owner.plotter.actors)
            self.assertIsNone(dialog.candidate)
            dialog.profile.setCurrentIndex(0)
            self.assertIsNotNone(dialog.candidate)
            self.assertIn(SEAM_PREVIEW, owner.plotter.actors)
            dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = edit
        self.assertFalse(owner.edit_feature_settings(outer))
        self.assertIs(owner.action_manager.parametric_graph, built)
        self.assertNotIn(SEAM_PREVIEW, owner.plotter.actors)
