"""Exact vector import placement and real fixed-panel viewport interaction."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import ezdxf
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.panel_inputs import PanelInputs
from UI.main.sketch_import_preview import VectorImportPreview
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dxf import import_sketch_dxf
from UI.model.parametric_sketch import build_sketch
from UI.model.sketch_import_placement import ImportPlacement, import_plane, local_import_preview
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_scene_constraints import dispose_viewport_test_widget


class ImportPlacementTest(unittest.TestCase):
    def test_exact_oriented_ellipse_arc_and_rational_ellipse_are_not_tessellated(self):
        drawing = ezdxf.new(units=ezdxf.units.MM)
        space = drawing.modelspace()
        space.add_ellipse((3., 1.), major_axis=(2., 2.), ratio=.5, start_param=.3, end_param=2.1)
        space.add_arc((0., 0.), 2., 45., 240., dxfattribs={'layer': 'Construction'})
        space.add_rational_spline([(5, 0), (5, 2), (7, 2)], weights=[1., math.sqrt(.5), 1.], degree=2)
        source = import_sketch_dxf(drawing)
        plane = import_plane(None, (False, 'XZ'))
        geometry, _ = local_import_preview(source)
        self.assertEqual(geometry.n_lines, 3)
        placement = ImportPlacement(2., 9., -7., 90.)
        final = placement.apply(source)
        ellipse, arc, nurbs = final['entities']
        self.assertAlmostEqual(ellipse['rotation'], 135.)
        self.assertEqual((ellipse['start_angle'], ellipse['end_angle']),
                         tuple(source['entities'][0][key] for key in ('start_angle', 'end_angle')))
        self.assertEqual(ellipse['radius_x'], source['entities'][0]['radius_x'] * 2.)
        self.assertTrue(arc['construction'])
        self.assertEqual(nurbs, source['entities'][2])
        self.assertIsNot(nurbs['weights'], source['entities'][2]['weights'])
        self.assertEqual(ellipse['type'], 'ellipse')
        self.assertEqual(final['points'][ellipse['center']], [7., -1.])
        np.testing.assert_allclose(placement.world([[3., 1.]], plane), [[7., 0., -1.]])
        with self.assertRaisesRegex(ValueError, 'coordinate range'):
            ImportPlacement(10_000., 1e6, 0., 0.).apply(source)

    def test_reflection_keeps_exact_finite_ellipse_portion_and_reverses_only_odd_trims(self):
        drawing = ezdxf.new(units=ezdxf.units.MM)
        space = drawing.modelspace()
        space.add_ellipse((3., 1.), major_axis=(2., 2.), ratio=.5, start_param=4.8, end_param=7.1)
        source = import_sketch_dxf(drawing)
        plane = import_plane(None, (False, 'XY'))

        def edge(params):
            sketch = build_sketch(plane, params['entities'], float, params['points'], [])
            (_, curve), = sketch.projectable_curves
            return curve

        base = edge(source)
        stations = [0., .1, .5, .8, 1.]
        for mirror in ((True, False), (False, True), (True, True)):
            placement = ImportPlacement(3., 11., -7., 27., *mirror)
            record = placement.apply(source)
            curve = edge(record)
            self.assertEqual(curve.geom_type, base.geom_type)
            self.assertAlmostEqual(curve.length, 3. * base.length, delta=.003)
            for station in stations:
                original = tuple(base.position_at(1. - station if mirror[0] != mirror[1] else station))
                expected = placement.world([original[:2]], plane)[0]
                np.testing.assert_allclose(tuple(curve.position_at(station)), expected, atol=.005)

    def test_world_planes_are_explicit_and_saved_id_never_falls_back_to_origin(self):
        for name, normal in (('XY', (0., 0., 1.)), ('XZ', (0., -1., 0.)), ('YZ', (1., 0., 0.))):
            self.assertEqual(tuple(import_plane(None, (False, name)).z_dir), normal)
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            import_plane(FeatureGraph(), (True, 'missing'))


class ImportPlacementPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_title.setCheckable(True)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.operation_panel.hide()
        owner.show_operation_panel = lambda dialog: (
            owner.operation_content.layout().addWidget(dialog), owner.operation_panel.show())
        owner.panel_inputs = PanelInputs(owner)
        owner.report_status = Mock()
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        self.manager = owner.action_manager = ActionManager(self.plotter)
        self.plotter.show(auto_close=False)
        self.plotter.view_xy()
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 26.

    def pixel(self, world):
        self.plotter.renderer.SetWorldPoint(*world, 1.)
        self.plotter.renderer.WorldToDisplay()
        return np.asarray(self.plotter.renderer.GetDisplayPoint()[:2])

    def pointer(self, cursor, *, click=False, release=False):
        self.plotter.iren.interactor.SetEventPosition(*map(round, cursor))
        self.manager._on_hover()
        if click:
            self.manager._on_click()
        if release:
            self.manager._finish_history_drag()

    def run_panel(self, path, command, drive):
        errors = []
        preview_objects = []
        original_begin = VectorImportPreview.begin

        def begin(preview):
            original_begin(preview)
            preview_objects.append(preview)

        def in_panel():
            if not preview_objects:
                errors.append(AssertionError('The real modal canvas panel was not entered.'))
                return
            preview, = preview_objects
            try:
                self.assertIs(self.owner.panel_inputs.active_dialog, preview.dialog)
                self.assertTrue(self.manager.interaction_locked)
                drive(preview)
            except BaseException as exc:
                errors.append(exc)
                preview.dialog.reject()

        with patch.object(VectorImportPreview, 'begin', new=begin), \
                patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), '')), \
                patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(in_panel)
            timer.start(0)
            command()
            timer.stop()
            for preview in preview_objects:
                dispose_viewport_test_widget(preview.dialog)
            if errors:
                raise errors[0]
            warning.assert_not_called()
        preview, = preview_objects
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertIsNone(self.manager.operation_scene_hover)
        self.assertIsNone(self.manager.operation_scene_release)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertTrue(self.owner.operation_panel.isHidden())
        self.assertFalse(preview.actors)
        self.assertFalse(preview.badges.labels)

    def test_live_svg_pick_and_scale_uses_reviewed_file_and_exact_closed_contour(self):
        path = Path(self.directory.name) / 'Bracket.svg'
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">'
                        '<rect width="8" height="6"/><circle cx="4" cy="3" r="1"/></svg>', encoding='utf-8')
        before_camera = self.plotter.camera_position

        def drive(preview):
            self.assertIsNone(self.manager.parametric_graph)
            self.assertEqual(len(preview.actors), 1)
            self.assertFalse(preview.actors[0].GetPickable())
            self.assertFalse(preview.actors[0].GetUseBounds())
            self.assertEqual(set(preview.badges.labels), {'origin', 'scale', 'rotation'})
            preview.pick.click()
            self.assertFalse(preview.badges.labels)
            self.pointer(self.pixel((3., 4., 0.)), click=True)
            self.assertAlmostEqual(preview.fields.x.value(), 3., delta=.08)
            self.assertAlmostEqual(preview.fields.y.value(), 4., delta=.08)
            handle = preview.badges.bounds('scale').center()
            cursor = np.array((handle.x(), handle.y()))
            self.pointer(cursor, click=True)
            self.assertEqual(preview.drag[0], 'scale')
            offset = self.pixel((5., 0., 0.)) - self.pixel((0., 0., 0.))
            self.pointer(cursor + offset, release=True)
            self.assertGreater(preview.fields.scale.value(), 1.3)
            preview.fields.scale.setValue(2.)
            preview.fields.rotation.setValue(90.)
            preview.refresh()
            preview.visible.setChecked(False)
            self.assertFalse(preview.actors)
            preview.visible.setChecked(True)
            self.assertTrue(preview.actors)
            self.assertIsNone(self.manager.parametric_graph)
            self.assertEqual(self.plotter.camera_position, before_camera)
            # Apply cannot unknowingly replace what the user just reviewed.
            path.write_text('<svg><rect width="1" height="1"/></svg>', encoding='utf-8')
            preview.accept.click()

        self.run_panel(path, self.owner.insert_svg, drive)
        graph = self.manager.parametric_graph
        sketch = graph.features[-1]
        face, = (face for face in graph.results[sketch.id].profiles if face.inner_wires())
        self.assertAlmostEqual(face.area, 4. * (48. - math.pi), places=5)
        self.assertEqual(len(face.inner_wires()), 1)
        self.assertEqual(sketch.parameters['entities'][-1]['type'], 'circle')
        self.assertAlmostEqual(sketch.parameters['entities'][-1]['radius'], 2.)
        self.assertEqual(self.plotter.camera_position, before_camera)
        self.assertTrue(self.manager.undo_solid())
        self.assertFalse(self.manager.parametric_graph.features)
        self.assertTrue(self.manager.redo_solid())
        saved = Path(self.directory.name) / 'Bracket.fcad'
        save_snapshot(saved, None, [], [], feature_graph=graph)
        loaded = load_snapshot(saved, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())

    def test_live_dxf_layer_units_world_plane_and_cancel_with_no_new_history(self):
        path = Path(self.directory.name) / 'Source.dxf'
        drawing = ezdxf.new(units=ezdxf.units.CM)
        drawing.modelspace().add_circle((1., 2.), .3, dxfattribs={'layer': 'Part'})
        drawing.modelspace().add_text('Unsupported', dxfattribs={'layer': 'Ignore'})
        drawing.saveas(path)
        self.manager.document_units = 'in'
        before_camera = self.plotter.camera_position
        expected = {}

        def drive(preview, *, accept):
            dialog = preview.dialog
            self.assertFalse(preview.accept.isEnabled())
            self.assertFalse(preview.actors)
            self.assertIn('TEXT', preview.note.text())
            item, = dialog.layers.findItems('Ignore', QtCore.Qt.MatchExactly)
            item.setCheckState(QtCore.Qt.Unchecked)
            dialog.units.setCurrentIndex(dialog.units.findData('mm'))
            dialog.plane.setCurrentIndex(dialog.plane.findData('YZ'))
            preview.fields.scale.setValue(3.)
            preview.fields.x.setValue(.5)
            preview.fields.y.setValue(-.25)
            preview.fields.rotation.setValue(-90.)
            preview.refresh()
            self.assertTrue(preview.accept.isEnabled())
            self.assertEqual(preview.fields.x.suffix(), ' in')
            geometry = preview.actors[0].GetMapper().GetInput()
            points = pv.wrap(geometry).points
            self.assertTrue(np.allclose(points[:, 0], 0.))
            self.assertIsNone(self.manager.parametric_graph)
            self.assertEqual(self.plotter.camera_position, before_camera)
            expected['local'] = (12.7 + 6., -6.35 - 3.)
            if accept:
                preview.accept.click()
            else:
                dialog.reject()

        self.run_panel(path, self.owner.import_dxf, lambda preview: drive(preview, accept=False))
        self.assertIsNone(self.manager.parametric_graph)
        self.assertFalse(self.manager.graph_undo)
        self.run_panel(path, self.owner.import_dxf, lambda preview: drive(preview, accept=True))
        graph = self.manager.parametric_graph
        sketch = graph.features[-1]
        face, = graph.results[sketch.id].profiles
        np.testing.assert_allclose(tuple(face.center()), (0., *expected['local']), atol=1e-8)
        self.assertAlmostEqual(face.area, math.pi * .9**2, places=6)
        self.assertTrue(self.manager.undo_solid())
        self.assertFalse(self.manager.parametric_graph.features)

    def test_dxf_one_sketch_per_layer_shares_verified_face_and_one_undo(self):
        path = Path(self.directory.name) / 'Panel.dxf'
        drawing = ezdxf.new(units=ezdxf.units.MM)
        space = drawing.modelspace()
        # The two layers touch geometrically, but must never become one profile.
        space.add_lwpolyline([(-3, -2), (0, -2), (0, 2), (-3, 2)], close=True, dxfattribs={'layer': 'Left'})
        space.add_lwpolyline([(0, -2), (4, -2), (4, 2), (0, 2)], close=True, dxfattribs={'layer': 'Right'})
        symbol = drawing.blocks.new('Center marks')
        symbol.add_point((1., 1.))
        space.add_blockref('Center marks', (3., -2.), dxfattribs={'layer': 'Construction'})
        drawing.saveas(path)
        datum = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [16., 12., 5.]})
        baseline = FeatureGraph([datum])
        self.manager.install_parametric_graph(baseline)
        face_index = next(i for i, face in enumerate(baseline.latest_solid.faces()) if face.normal_at().Z > .9)
        self.manager.selected_face_ids.add(face_index)
        expected_height = baseline.latest_solid.faces()[face_index].center().Z

        def drive(preview):
            dialog = preview.dialog
            self.assertIsNotNone(dialog.face)
            dialog.plane.setCurrentIndex(dialog.plane.findData('selected-face'))
            dialog.separate.setChecked(True)
            preview.refresh()
            self.assertIs(self.manager.parametric_graph, baseline)
            self.assertTrue(preview.accept.isEnabled())
            self.assertIn('3', preview.note.text())
            self.assertEqual(preview.actors[0].GetMapper().GetInput().GetNumberOfLines(), 8)
            self.assertEqual(preview.actors[1].GetMapper().GetInput().GetNumberOfPoints(), 1)
            for actor in preview.actors:
                heights = pv.wrap(actor.GetMapper().GetInput()).points[:, 2]
                self.assertTrue(np.allclose(heights, expected_height + .00015))
            preview.accept.click()

        self.run_panel(path, self.owner.import_dxf, drive)
        graph = self.manager.parametric_graph
        support, marks, left, right = graph.features[1:]
        self.assertEqual(support.input_id, datum.id)
        self.assertEqual(support.parameters['face']['kind'], 'face')
        self.assertEqual([feature.name for feature in (marks, left, right)],
                         ['Panel - Construction', 'Panel - Left', 'Panel - Right'])
        self.assertTrue(all(sketch.input_id == support.id for sketch in (marks, left, right)))
        self.assertEqual(list(marks.parameters['points'].values()), [[4., -1.]])
        self.assertFalse(marks.parameters['entities'])
        self.assertAlmostEqual(graph.results[left.id].profiles[0].area, 12.)
        self.assertAlmostEqual(graph.results[right.id].profiles[0].area, 16.)
        self.assertAlmostEqual(graph.results[right.id].profiles[0].center().Z, expected_height)
        self.assertEqual(graph.latest_solid_id, baseline.latest_solid_id)
        self.assertEqual(graph.latest_solid.volume, baseline.latest_solid.volume)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline.to_data())
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())
        project = Path(self.directory.name) / 'Panel.fcad'
        save_snapshot(project, graph.latest_solid, [], [], feature_graph=graph)
        loaded = load_snapshot(project, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assertAlmostEqual(loaded.results[right.id].profiles[0].center().Z, expected_height)
