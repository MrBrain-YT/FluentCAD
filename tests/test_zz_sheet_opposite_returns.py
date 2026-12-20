"""Two exact sheet edge returns, selective development and durable output."""

from dataclasses import replace
import csv
import json
from math import pi, radians
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import ezdxf
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_sheet_edge_flange import flat
from test_zz_sheet_parallel_bends import append, custom_stock
from UI.main.content import LayoutManager
from UI.main.panel_inputs import PanelInputs
from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief
from UI.main.sheet_opposite_returns_dialog import open_opposite_returns
from UI.main.sheet_parallel_bend_dialog import open_parallel_bend
from UI.main.sheet_unfold_dialog import open_sheet_unfold_operation
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, RebuildError
from UI.model.sheet_corner_relief import SHEET_CORNER_RELIEF_KIND, corner_relief_parameters
from UI.model.sheet_flat_pattern import (
    SHEET_FLAT_PATTERN_KIND, export_bend_table_csv, export_split_flat_pattern_dxf, flat_pattern_input,
)
from UI.model.sheet_parallel_bends import (
    BEND_POSITIONS, OPPOSITE_RETURN_KIND, PARALLEL_BEND_KIND, bend_for_face, capture_strip_punch,
    parallel_spec_from_history, strip_fold_frame,
)
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot


FLANGE = {'mode': 'flange', 'direction': 'positive', 'height': 'straight', 'radius': 2., 'length': 9., 'angle': 90.}
OPEN = {'mode': 'open', 'direction': 'positive', 'gap': 2., 'length': 5.}
ROLL = {'mode': 'rolled', 'direction': 'negative', 'gap': 3.}
TEAR = {'mode': 'teardrop', 'direction': 'negative', 'gap': 2., 'length': 2., 'angle': 225.}


def pair(graph, first=FLANGE, second=OPEN, *, axis=0):
    return append(graph, OPPOSITE_RETURN_KIND, {'axis': axis, 'ends': [dict(first), dict(second)]})


def transverse_faces(shape, axis):
    return [face for face in shape.solids()[-1].faces() if face.geom_type == cad.GeomType.PLANE and
            abs(face.normal_at().dot(axis)) >= 1. - 1.e-7]


class OppositeReturnsTest(TestCase):
    def test_exact_independent_bends_keep_rotated_base_and_unrelated_body(self):
        for axis, dimensions in ((0, (40., 20.)), (1, (20., 40.))):
            for orientation in ('normal', 'reverse', 'center'):
                with self.subTest(axis=axis, orientation=orientation):
                    source, base = flat(orientation, rotated=True, stock_location=(-70., -65., 40.))
                    graph, edge = pair(source, second=TEAR, axis=axis)
                    spec = parallel_spec_from_history(base, edge, graph.results, graph.values_for)
                    self.assertEqual(len(graph.latest_solid.solids()), 2)
                    self.assertTrue(graph.latest_solid.solids()[0].is_same(source.latest_solid.solids()[0]))
                    self.assertEqual(graph.body_names[edge.id], source.body_names[base.id])
                    for value, expected_leg in zip(spec.legs, (9., dimensions[0], 2.), strict=True):
                        self.assertAlmostEqual(value, expected_leg)
                    self.assertEqual([bend.angle for bend in spec.bends], [90., 225.])
                    self.assertEqual([bend.direction for bend in spec.bends], ['positive', 'negative'])
                    expected = source.latest_solid.volume + (11. + radians(90.) * (2. + spec.thickness / 2.) +
                               radians(225.) * (1. + spec.thickness / 2.)) * dimensions[1] * spec.thickness
                    self.assertAlmostEqual(graph.latest_solid.volume, expected, places=6)
                    frame = strip_fold_frame(spec, {'k': .4, 'stationary': 1, 'selected_bends': [0, 1]})
                    point, normal = frame.drill(frame.pattern.straight_legs[1][1] + dimensions[0]/2,
                                                dimensions[1]/2, 1)
                    self.assertTrue(source.latest_solid.solids()[-1].is_inside(point + normal*spec.thickness/2))
                    self.assertTrue(graph.latest_solid.solids()[-1].is_inside(point + normal*spec.thickness/2))

    def test_per_edge_extent_to_named_plane_and_projected_face_height(self):
        graph, base = flat('normal')
        target = Feature.create('Stop plane', 'datum_plane', {'origin': [0., 0., 22.]})
        graph = graph.inserting(len(graph.features), [target])
        right = {**FLANGE, 'height': 'outer', 'length': 13.}
        left = {**FLANGE, 'height': 'plane', 'target_plane_id': target.id}
        del left['length']
        built, edge = pair(graph, left, right)
        spec = parallel_spec_from_history(base, edge, built.results, built.values_for)
        self.assertAlmostEqual(spec.legs[0], 15. - 2. - spec.thickness)
        self.assertAlmostEqual(spec.legs[-1], 13. - 2. - spec.thickness)
        tips = transverse_faces(built.latest_solid, spec.plane.z_dir)
        self.assertTrue(any(abs(face.center().Z - 22.) <= 1.e-7 for face in tips))
        self.assertIn(edge.id, [step.id for step in built.deletion_order(target.id)])
        suppressed = built.with_suppression([target.id], True)
        self.assertNotIn(edge.id, suppressed.results)
        self.assertIn('end plane', suppressed.blocked[edge.id])

    def test_rolls_have_no_phantom_panel_and_can_open_or_refold_independently(self):
        source, base = flat('center', rotated=True)
        graph, edge = pair(source, ROLL, {**ROLL, 'direction': 'positive', 'gap': 4.})
        spec = parallel_spec_from_history(base, edge, graph.results, graph.values_for)
        self.assertEqual(spec.legs, (0., 40., 0.))
        options = {'k': .38, 'stationary': 1, 'selected_bends': [0]}
        opened, step = append(graph, UNFOLD_KIND, options)
        self.assertIsNotNone(opened.latest_solid)
        self.assertEqual(opened.body_names[step.id], graph.body_names[edge.id])
        visible_bends = {bend_for_face(spec, face) for face in graph.latest_solid.faces()
                         if face.geom_type == cad.GeomType.CYLINDER}
        self.assertEqual(visible_bends, {0, 1})
        frame = strip_fold_frame(spec, options)
        with self.assertRaisesRegex(ValueError, 'no straight panel'):
            strip_fold_frame(spec, {**options, 'stationary': 0})
        x = frame.pattern.straight_legs[1][1] + 8.
        cut = capture_strip_punch({'x': x, 'y': 5., 'diameter': 2.}, frame)
        punched, _ = append(opened, UNFOLD_HOLE_KIND, cut)
        folded, refold = append(punched, REFOLD_KIND, {})
        self.assertAlmostEqual(folded.latest_solid.volume, graph.latest_solid.volume - pi * spec.thickness, places=5)
        self.assertEqual(len(flat_pattern_input(folded, refold.id).develop(.38).holes), 1)

    def test_original_cutouts_k_and_two_exact_bend_exports(self):
        base_graph, base = custom_stock()
        graph, edge = pair(base_graph)
        spec = flat_pattern_input(graph, edge.id)
        self.assertEqual(len(spec.base_punches), 3)
        table = spec.develop(.41)
        self.assertEqual((len(table.holes), len(table.rectangles), len(table.slots)), (1, 1, 1))
        self.assertLess(table.bend_guides[0].center[0][0], table.bend_guides[1].center[0][0])
        self.assertTrue(all(guide.direction == 'positive' for guide in table.bend_guides))
        full, _ = append(graph, UNFOLD_KIND, {'k': .41, 'stationary': 1, 'selected_bends': [0, 1]})
        self.assertAlmostEqual(full.latest_solid.volume, table.area * spec.thickness, places=6)
        with TemporaryDirectory() as loc:
            cut, bend = export_split_flat_pattern_dxf(table, Path(loc, 'returns.dxf'))
            dxf = ezdxf.readfile(cut)
            self.assertEqual(len(dxf.modelspace().query('CIRCLE')), 1)
            self.assertEqual(len(dxf.modelspace().query('LWPOLYLINE')), 3)
            guides = ezdxf.readfile(bend).modelspace()
            self.assertGreaterEqual(len(guides.query('LINE')), 2)
            csv_path = export_bend_table_csv(spec, .41, Path(loc, 'returns.csv'))
            with open(csv_path, encoding='utf-8', newline='') as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(len(rows), 3)
            self.assertEqual((rows[1][1], rows[2][1]), ('UP', 'UP'))
            self.assertEqual((float(rows[1][2]), float(rows[2][2])), (90., 180.))

    def test_unsafe_hem_and_irregular_settings_reject_entire_operation(self):
        base_graph, _ = flat('normal')
        solid = base_graph.latest_solid
        with self.assertRaisesRegex(RebuildError, 'before the opposite edge'):
            pair(base_graph, {**OPEN, 'length': 41.}, FLANGE)
        with self.assertRaisesRegex(RebuildError, 'nonadjacent panels'):
            pair(base_graph, {**OPEN, 'length': 24.}, {**OPEN, 'length': 24.})
        with self.assertRaisesRegex(RebuildError, '185'):
            pair(base_graph, {**TEAR, 'angle': 180.}, OPEN)
        with self.assertRaisesRegex(RebuildError, 'full edges'):
            pair(base_graph, axis=2)
        self.assertIs(base_graph.latest_solid, solid)

    def test_names_and_format_round_trip_including_saved_flat_pattern(self):
        graph, _ = flat('reverse')
        formed, feature = pair(graph)
        pattern = Feature.create('Saved pattern', SHEET_FLAT_PATTERN_KIND,
                                 {'k': .47, 'centerline': True, 'extents': True}, feature.id)
        saved = formed.inserting(len(formed.features), [pattern])
        with TemporaryDirectory() as loc:
            path, bad = (Path(loc, name) for name in ('paired-sheet.fcad', 'old.fcad'))
            save_snapshot(path, saved.latest_solid, [], [], feature_graph=saved)
            with ZipFile(path) as archive, ZipFile(bad, 'w') as legacy:
                data = json.loads(archive.read('manifest.json'))
                self.assertEqual(data['version'], 248)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**data, 'version': 247})
                                    if name == 'manifest.json' else archive.read(name))
            *_, restored = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(restored.results[pattern.id], saved.results[pattern.id])
            self.assertEqual(restored.body_names[feature.id], saved.body_names[feature.id])
            with self.assertRaisesRegex(ValueError, 'opposite edge returns'):
                load_snapshot(bad, include_feature_graph=True)


class IndependentCornerReturnsTest(TestCase):
    def test_adjacent_radii_angles_and_directions_match_one_cut_and_bend_csv(self):
        for corner in ('x-min/y-max', 'x-max/y-min'):
            graph, base = flat('reverse', rotated=True, circles=True)
            data = corner_relief_parameters(corner, 'negative', 2., 8., 2.5, relief_profile='round',
                 base_cutouts=True, length_y=6., bend_settings={'radius_y': 3., 'angle_x': 60.,
                                                               'angle_y': 75., 'direction_y': 'positive'})
            bent, feature = append(graph, SHEET_CORNER_RELIEF_KIND, data)
            spec = flat_pattern_input(bent, feature.id)
            blank = spec.develop(.35)
            x_allowance, y_allowance = [radians(a) * (r + 2. * .35) for r, a in ((2., 60.), (3., 75.))]
            self.assertAlmostEqual(blank.allowance, x_allowance + y_allowance)
            self.assertAlmostEqual(blank.length, 40. + 8. + x_allowance)
            self.assertAlmostEqual(blank.width, 20. + 6. + y_allowance)
            self.assertEqual([guide.direction for guide in blank.bend_guides], ['negative', 'positive'])
            difference = (8. + radians(60.) * 3.) * 17.5 + (6. + radians(75.) * 4.) * 37.5 - pi * 2.5**2 / 4.
            self.assertAlmostEqual(bent.latest_solid.volume, graph.latest_solid.volume + 2. * difference, places=5)
            local_sheet = graph.results[base.input_id].plane.to_local_coords(bent.latest_solid)
            extents = local_sheet.bounding_box()
            self.assertLess(extents.min.Z, -3.)
            self.assertGreater(extents.max.Z, 3.)
            self.assertEqual(len(blank.outline_arcs), 1)
            radii = [round(face.radius, 6) for face in local_sheet.faces() if face.geom_type == cad.GeomType.CYLINDER]
            self.assertIn(4., radii)
            self.assertIn(5., radii)
            with TemporaryDirectory() as loc:
                path = Path(loc, 'independent-corner.fcad')
                save_snapshot(path, bent.latest_solid, [], [], feature_graph=bent)
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 249)
                *_, restored = load_snapshot(path, include_feature_graph=True)
                self.assertEqual(restored.feature_step(feature.id).parameters, data)
                csv_path = export_bend_table_csv(spec, .35, Path(loc, 'independent-corner.csv'))
                with open(csv_path, encoding='utf-8', newline='') as stream:
                    _, first, second = list(csv.reader(stream))
                self.assertEqual((first[1], second[1]), ('DOWN', 'UP'))
                self.assertEqual(tuple(map(float, first[2:4])), (60., 2.))
                self.assertEqual(tuple(map(float, second[2:4])), (75., 3.))
                self.assertAlmostEqual(float(first[6]), x_allowance)
                self.assertAlmostEqual(float(second[6]), y_allowance)

    def test_invalid_independent_corner_angle_is_rejected_without_touching_base(self):
        graph, _ = flat('center')
        data = corner_relief_parameters('x-max/y-max', 'positive', 2., 8., 2.5,
                 bend_settings={'radius_y': 3., 'angle_x': 45., 'angle_y': 120., 'direction_y': 'negative'})
        base = graph.latest_solid
        with self.assertRaisesRegex(RebuildError, 'from 1 to 90'):
            append(graph, SHEET_CORNER_RELIEF_KIND, data)
        self.assertIs(graph.latest_solid, base)


class PositionedBendsTest(TestCase):
    def test_numeric_bend_centers_follow_stock_edge_expression_and_reversed_reference(self):
        graph, base = flat('center', rotated=True)
        graph.set_parameters({**graph.parameters, 'first_station': 9.})
        rows = [dict(distance='first_station', radius=2., angle=45., direction='positive'),
                dict(distance=25., radius=1.5, angle=60., direction='negative')]
        args = {BEND_POSITIONS: rows, 'axis': 0, 'origin_side': 'max', 'stationary': 0}
        formed, feature = append(graph, PARALLEL_BEND_KIND, args)
        spec = parallel_spec_from_history(base, feature, formed.results, formed.values_for)
        self.assertEqual(spec.stationary, 2)
        for actual, expected in zip((bend.station for bend in spec.bends), (15., 31.), strict=True):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual([bend.direction for bend in spec.bends], ['negative', 'positive'])
        self.assertAlmostEqual(formed.latest_solid.volume, graph.latest_solid.volume, places=6)
        folded, _ = append(formed, UNFOLD_KIND, {'k': .5, 'stationary': 2, 'selected_bends': [0, 1]})
        self.assertAlmostEqual(folded.latest_solid.volume, graph.latest_solid.volume, places=6)
        formed.set_parameters({**formed.parameters, 'first_station': 11.})
        edited = parallel_spec_from_history(base, feature, formed.results, formed.values_for)
        self.assertAlmostEqual(edited.bends[-1].station, 29.)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'numeric-bends.fcad')
            save_snapshot(path, formed.latest_solid, [], [], feature_graph=formed)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 250)
            *_, restored = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(restored.feature_step(feature.id).parameters, args)

    def test_edit_refuses_reordering_or_overlapping_numerical_bend_zones(self):
        graph, _ = flat('center')
        graph.set_parameters({**graph.parameters, 'bend_station': 8.})
        args = {'axis': 0, 'origin_side': 'min', 'stationary': 0, BEND_POSITIONS: [
            dict(distance='bend_station', radius=2., angle=80., direction='positive'),
            dict(distance=22., radius=2., angle=80., direction='negative')]}
        formed, feature = append(graph, PARALLEL_BEND_KIND, args)
        formed.set_parameters({**formed.parameters, 'bend_station': 27.})
        self.assertIn('increasing bend distances', formed.blocked[feature.id])
        formed.set_parameters({**formed.parameters, 'bend_station': 21.})
        self.assertIn('bend zones overlap', formed.blocked[feature.id])
        formed.set_parameters({**formed.parameters, 'bend_station': 8.})
        self.assertIn(feature.id, formed.results)


class OppositeReturnsViewportTest(TestCase):
    def test_hosted_pair_preview_reselect_cancel_and_save_single_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _ = flat('normal')
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.document_units = 'cm'
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.close_window, owner.window)
        owner.action_manager = manager
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_panel.hide()
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_title.setCheckable(True)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.operation_scroll = QtWidgets.QScrollArea(owner.operation_panel)
        owner.sync_cube_navigation = Mock()
        owner.report_status = Mock()
        owner.panel_inputs = PanelInputs(owner)
        issues = []

        def review(accept):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIs(dialog.parent(), owner.operation_content)
                self.assertFalse(owner.operation_panel.property('verticallyCentered'))
                second = dialog.ends[1]
                second.mode.setCurrentIndex(second.mode.findData('teardrop'))
                self.assertEqual(float(second.fields['angle'].text()), 225.)
                second.fields['length'].setText('0,2')
                self.assertTrue(dialog.preview(), dialog.notice.text())
                self.assertEqual(float(dialog.candidate.features[-1].parameters['ends'][1]['length']), 2.)
                self.assertFalse(scene.actors['sheet-opposite-returns-preview'].GetPickable())
                self.assertIs(manager.parametric_graph, graph)
                if accept:
                    dialog.accept()
                else:
                    dialog.axis.setCurrentIndex(dialog.axis.findData(1))
                    self.assertNotIn('sheet-opposite-returns-preview', scene.actors)
                    self.assertIsNone(dialog.candidate)
                    dialog.reject()
            except Exception as error:
                issues.append(error)
                dialog.reject()

        QtCore.QTimer.singleShot(0, lambda: review(False))
        self.assertFalse(open_opposite_returns(owner))
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(issues)
        self.assertFalse(manager.graph_undo)
        QtCore.QTimer.singleShot(0, lambda: review(True))
        self.assertTrue(open_opposite_returns(owner), issues)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(issues)
        self.assertTrue(owner.operation_panel.isHidden())
        self.assertNotIn('sheet-opposite-returns-preview', scene.actors)
        self.assertEqual(manager.parametric_graph.features[-1].kind, OPPOSITE_RETURN_KIND)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

        def corner():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertTrue(dialog.property('anchorUnderCube'))
                dialog.findChild(QtWidgets.QCheckBox, 'sheetCornerReliefDifferentBends').setChecked(True)
                radius = dialog.findChild(QtWidgets.QLineEdit, 'sheetCornerReliefRadius_Y')
                radius.setText('0,3')
                dialog.findChild(QtWidgets.QLineEdit, 'sheetCornerReliefAngle_X').setText('60')
                direction = dialog.findChild(QtWidgets.QComboBox, 'sheetCornerReliefDirectionY')
                direction.setCurrentIndex(direction.findData('negative'))
                dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
                if dialog.result() != QtWidgets.QDialog.Accepted:
                    raise AssertionError('The corner was not accepted.')
            except Exception as error:
                issues.append(error)
                dialog.reject()

        manager.document_units = 'cm'
        QtCore.QTimer.singleShot(0, corner)
        self.assertTrue(open_sheet_corner_relief(owner), issues)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(issues)
        corner_step = manager.parametric_graph.features[-1]
        self.assertEqual(corner_step.kind, SHEET_CORNER_RELIEF_KIND)
        self.assertEqual(float(corner_step.parameters['bend_settings']['radius_y']), 3.)
        self.assertEqual(corner_step.parameters['bend_settings']['angle_x'], 60.)
        self.assertEqual(corner_step.parameters['bend_settings']['direction_y'], 'negative')
        self.assertTrue(manager.undo_solid())

        def numerical():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'positionBendDialog')
                dialog.rows[0].fields['distance'].setText('1,1')
                dialog.rows[1].fields['distance'].setText('2,9')
                dialog.findChild(QtWidgets.QPushButton, 'positionBendPreview').click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                self.assertFalse(scene.actors['sheet-parallel-bend-preview'].GetPickable())
                dialog.apply.click()
                if dialog.result() != QtWidgets.QDialog.Accepted:
                    raise AssertionError('The numerical bends were not accepted.')
            except Exception as error:
                issues.append(error)
                dialog.reject()

        QtCore.QTimer.singleShot(0, numerical)
        self.assertTrue(open_parallel_bend(owner, distance=True), issues)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(issues)
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, PARALLEL_BEND_KIND)
        self.assertAlmostEqual(float(step.parameters[BEND_POSITIONS][0]['distance']), 11.)
        self.assertAlmostEqual(float(step.parameters[BEND_POSITIONS][1]['distance']), 29.)
        self.assertNotIn('sheet-parallel-bend-preview', scene.actors)
        self.assertIsNotNone(app)

    @staticmethod
    def close_window(window):
        window.close()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)
