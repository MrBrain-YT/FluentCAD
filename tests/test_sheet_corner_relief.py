"""One real corner treatment, shared by two exact native sheet bends."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import ezdxf
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.sheet_corner_relief import (CORNER_RELIEF_CORNERS, SHEET_CORNER_RELIEF_KIND,
                                          corner_relief_parameters)
from UI.model.sheet_flat_pattern import export_flat_pattern_dxf, flat_pattern_input
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


class SheetCornerReliefTest(unittest.TestCase):
    def make_feature(self, base, corner='x-max/y-max', direction='positive', setback=2.):
        return Feature.create('Corner Relief', SHEET_CORNER_RELIEF_KIND,
                              corner_relief_parameters(corner, direction, 'inside', 'straight', setback), base.id)

    def test_exact_cylinders_volume_and_body_identity_on_all_corners(self):
        for corner in CORNER_RELIEF_CORNERS:
            for direction in ('positive', 'negative'):
                with self.subTest(corner=corner, direction=direction):
                    graph, base = flat('reverse', rotated=True, stock_location=(-40, 0, 0))
                    bend = self.make_feature(base, corner, direction)
                    result = graph.inserting(len(graph.features), [bend])
                    sheet = result.results[bend.id].solids()[-1]
                    self.assertTrue(sheet.is_valid)
                    self.assertEqual(len(result.latest_solid.solids()), 2)
                    self.assertTrue(result.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
                    self.assertEqual(result.body_names[bend.id], graph.body_names[base.id])
                    self.assertAlmostEqual(sheet.volume, 1600 - 8 + 2 * (60 - 4) * (12 + 4 * math.pi / 2.),
                                           places=5)
                    radii = [round(face.radius, 8) for face in sheet.faces() if face.geom_type == cad.GeomType.CYLINDER]
                    self.assertEqual(sorted(radii), [3., 3., 5., 5.])
                    limits = graph.results[base.input_id].plane.to_local_coords(sheet).bounding_box()
                    if direction == 'positive':
                        self.assertAlmostEqual(limits.max.Z, 15., places=6)
                    else:
                        self.assertAlmostEqual(limits.min.Z, -17., places=6)

    def test_round_cutout_is_native_and_develops_as_one_clockwise_dxf_arc_in_every_corner(self):
        for corner in CORNER_RELIEF_CORNERS:
            with self.subTest(corner=corner), tempfile.TemporaryDirectory() as loc:
                direction = 'positive' if corner.startswith('x-max') else 'negative'
                graph, base = flat('reverse', rotated=True)
                relief = Feature.create('Round corner', SHEET_CORNER_RELIEF_KIND,
                                        corner_relief_parameters(corner, direction, 3., 12., 2.5,
                                                                 relief_profile='round'), base.id)
                graph = graph.inserting(len(graph.features), [relief])
                sheet = graph.latest_solid
                self.assertTrue(sheet.is_valid)
                blank = flat_pattern_input(graph, relief.id).develop(.5)
                removed = 2.5 ** 2 * math.pi / 4.
                expected_area = 40. * 20. - removed + (12. + 2. * math.pi) * (60. - 5.)
                self.assertAlmostEqual(blank.area, expected_area)
                self.assertAlmostEqual(sheet.volume, 2. * expected_area, places=5)
                radii = [round(face.radius, 8) for face in sheet.faces() if face.geom_type == cad.GeomType.CYLINDER]
                self.assertEqual(sorted(radii), [2.5, 3., 3., 5., 5.])
                (index, midpoint), = blank.outline_arcs
                a, b = blank.outline[index], blank.outline[(index + 1) % len(blank.outline)]
                center = ((a[0] + b[0] + b[1] - a[1]) / 2., (a[1] + b[1] - b[0] + a[0]) / 2.)
                for sample in (a, midpoint, b):
                    self.assertAlmostEqual(math.dist(center, sample), 2.5)
                path = Path(loc, 'relief.dxf')
                export_flat_pattern_dxf(blank, path, centerline=True)
                model = ezdxf.readfile(path).modelspace()
                line, = model.query('LWPOLYLINE')
                self.assertTrue(line.closed)
                self.assertEqual(len(model.query('LINE')), 2)
                bulges = [point[-1] for point in line.get_points('xyb')]
                self.assertAlmostEqual(bulges[index], -math.tan(math.pi / 8.))
                self.assertEqual(sum(bulge != 0. for bulge in bulges), 1)
                project = Path(loc, 'relief.fcad')
                save_snapshot(project, sheet, [], [], feature_graph=graph)
                self.assertEqual(archive_version(project), 182)
                reopened = load_snapshot(project, include_feature_graph=True)[-1]
                self.assertEqual(flat_pattern_input(reopened, relief.id).develop(.5), blank)

    def test_supported_stock_holes_stay_in_developed_stock_frame_and_export(self):
        for corner, mode in (('x-min/y-min', 'round'), ('x-max/y-min', None), ('x-max/y-max', 'round')):
            with self.subTest(corner=corner), tempfile.TemporaryDirectory() as loc:
                graph, base = flat(rotated=True, circles=True, rectangle=True)
                flange = Feature.create('Corner with holes', SHEET_CORNER_RELIEF_KIND, corner_relief_parameters(
                    corner, 'positive', 3., 12., 2.5, relief_profile=mode, base_cutouts=True), base.id)
                graph = graph.inserting(len(graph.features), [flange])
                pattern = flat_pattern_input(graph, flange.id).develop(.5)
                shift = pattern.allowance + 12.
                dx = shift if corner.startswith('x-min') else 0.
                dy = shift if corner.endswith('y-min') else 0.
                self.assertEqual(len(pattern.holes), 2)
                for actual, expected in zip(pattern.holes, ((10. + dx, 8. + dy, 1.5),
                                                          (22. + dx, 9. + dy, 2.5)), strict=True):
                    for value, target in zip(actual, expected, strict=True):
                        self.assertAlmostEqual(value, target)
                (x, y, w, h, angle), = pattern.rectangles
                self.assertAlmostEqual(x, 27.1 + dx)
                self.assertAlmostEqual(y, 14.7 + dy)
                self.assertAlmostEqual(w * h, 15.)
                self.assertNotEqual(angle % 90., 0.)
                self.assertAlmostEqual(graph.latest_solid.volume, 2. * pattern.area, places=5)
                cut = Path(loc, 'holey-corner.dxf')
                export_flat_pattern_dxf(pattern, cut)
                drawing = ezdxf.readfile(cut).modelspace()
                self.assertEqual(len(drawing.query('CIRCLE[layer=="CUT_INNER"]')), 2)
                self.assertEqual(len(drawing.query('LWPOLYLINE[layer=="CUT_INNER"]')), 1)
                project = Path(loc, 'holey-corner.fcad')
                save_snapshot(project, graph.latest_solid, [], [], feature_graph=graph)
                self.assertEqual(archive_version(project), 183)
                reopened = load_snapshot(project, include_feature_graph=True)[-1]
                reloaded = flat_pattern_input(reopened, flange.id).develop(.5)
                self.assertAlmostEqual(reloaded.area, pattern.area)
                self.assertEqual(reloaded.rectangles, pattern.rectangles)

    def test_triangular_relief_with_asymmetric_legs_matches_developed_contour_and_archive(self):
        for corner in CORNER_RELIEF_CORNERS:
            with self.subTest(corner=corner), tempfile.TemporaryDirectory() as loc:
                prefix, base = flat('reverse', rotated=True, circles=True)
                relief = Feature.create('Triangular corner', SHEET_CORNER_RELIEF_KIND,
                                        corner_relief_parameters(corner, 'negative', 3., 12., 2.5,
                                                                 relief_profile='triangle', base_cutouts=True,
                                                                 length_y=5.), base.id)
                graph = prefix.inserting(len(prefix.features), [relief])
                sheet = graph.latest_solid
                self.assertTrue(sheet.is_valid)
                blank = flat_pattern_input(graph, relief.id).develop(.5)
                extension_x, extension_y = 12. + 2. * math.pi, 5. + 2. * math.pi
                self.assertAlmostEqual(blank.length, 40. + extension_x)
                self.assertAlmostEqual(blank.width, 20. + extension_y)
                self.assertEqual(blank.outline_arcs, ())
                self.assertEqual(len(blank.bend_guides), 2)
                dx = extension_x if corner.startswith('x-min') else 0.
                dy = extension_y if corner.endswith('y-min') else 0.
                self.assertAlmostEqual(blank.holes[0][0], 10. + dx)
                self.assertAlmostEqual(blank.holes[0][1], 8. + dy)
                perimeter_area = sum(x * b - y * a for (x, y), (a, b) in
                                     zip(blank.outline, (*blank.outline[1:], blank.outline[0]), strict=True)) / 2.
                expected = 800. - .5 * 2.5 ** 2 + extension_x * 17.5 + extension_y * 37.5
                self.assertAlmostEqual(perimeter_area, expected, places=7)
                material = expected - math.pi * (1.5 ** 2 + 2.5 ** 2)
                self.assertAlmostEqual(blank.area, material, places=7)
                self.assertAlmostEqual(sheet.volume, 2. * material, places=5)
                path = Path(loc, 'triangular.fcad')
                save_snapshot(path, sheet, [], [], feature_graph=graph)
                self.assertEqual(archive_version(path), 214)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(flat_pattern_input(reopened, relief.id).develop(.5), blank)

    def test_existing_cutout_collision_rejects_both_profiles_without_mutating_the_stock(self):
        for mode in ('round', None):
            graph, base = flat(circles=True)
            original = graph.to_data()
            flange = Feature.create('Intersecting relief', SHEET_CORNER_RELIEF_KIND, corner_relief_parameters(
                'x-min/y-min', 'positive', 3., 12., 14., relief_profile=mode, base_cutouts=True), base.id)
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'intersects or touches'):
                graph.inserting(len(graph.features), [flange])
            self.assertEqual(graph.to_data(), original)

    def test_rebuild_uses_setback_expression_and_saved_operation_identity(self):
        graph, base = flat()
        graph.set_parameters({**graph.parameters, 'relief_width': 2.})
        bend = self.make_feature(base, setback='relief_width')
        initial = graph.inserting(len(graph.features), [bend])
        initial.set_parameters({**initial.parameters, 'relief_width': 3.})
        solid = initial.latest_solid
        self.assertAlmostEqual(solid.volume, 1600 - 18 + 2 * (60 - 6) * (12 + 4 * math.pi / 2.), places=6)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'relief.fcad')
            save_snapshot(path, solid, [], [], feature_graph=initial)
            self.assertEqual(archive_version(path), 169)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(bend.id), bend)
        self.assertEqual(loaded.body_names[bend.id], initial.body_names[bend.id])
        self.assertAlmostEqual(loaded.latest_solid.volume, solid.volume, places=6)

    def test_full_width_cutout_and_holed_stock_are_rejected(self):
        graph, base = flat()
        feature = self.make_feature(base, setback=20.)
        with self.assertRaisesRegex(ValueError, 'setback'):
            graph.inserting(len(graph.features), [feature])
        self.assertEqual(graph.latest_solid_id, base.id)

        graph, base = flat(circles=True)
        invalid = replace(self.make_feature(base), name='No holes supported')
        with self.assertRaisesRegex(ValueError, 'without cutouts'):
            graph.inserting(len(graph.features), [invalid])
        self.assertEqual(graph.latest_solid_id, base.id)


class SheetCornerReliefPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_preview_cancel_and_timeline_edit(self):
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.report_status = Mock()
        owner.action_manager = manager = ActionManager(plotter)
        manager.document_units = 'cm'
        graph, base = flat()
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        original = manager.parametric_graph

        def drive(dialog, *, accept, setback):
            self.addCleanup(dispose_viewport_test_widget, dialog)
            self.assertEqual(dialog.objectName(), 'sheetCornerRelief')
            field = dialog.findChild(QtWidgets.QLineEdit, 'sheetCornerReliefSetback')
            field.setText(setback)
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            preview = next(button for button in buttons.buttons()
                           if buttons.buttonRole(button) == QtWidgets.QDialogButtonBox.ActionRole)
            preview.click()
            self.assertIn('sheet-corner-relief-preview', plotter.actors)
            self.assertFalse(plotter.actors['main_part'].GetVisibility())
            buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()

        with patch('UI.main.sheet_corner_relief_dialog.run_viewport_tool',
                   side_effect=lambda owner, dialog: drive(dialog, accept=False, setback='.25')):
            self.assertFalse(open_sheet_corner_relief(owner))
        self.assertIs(manager.parametric_graph, original)
        self.assertNotIn('sheet-corner-relief-preview', plotter.actors)
        self.assertTrue(plotter.actors['main_part'].GetVisibility())

        with patch('UI.main.sheet_corner_relief_dialog.run_viewport_tool',
                   side_effect=lambda owner, dialog: drive(dialog, accept=True, setback='.25')):
            self.assertTrue(open_sheet_corner_relief(owner))
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, SHEET_CORNER_RELIEF_KIND)
        self.assertEqual(step.input_id, base.id)
        self.assertEqual(float(step.parameters['setback']), 2.5)
        with patch('UI.main.sheet_corner_relief_dialog.run_viewport_tool',
                   side_effect=lambda owner, dialog: drive(dialog, accept=True, setback='.3')):
            self.assertTrue(open_sheet_corner_relief(owner, edit_id=step.id))
        self.assertEqual(manager.parametric_graph.features[-1].id, step.id)
        self.assertEqual(float(manager.parametric_graph.features[-1].parameters['setback']), 3.)
