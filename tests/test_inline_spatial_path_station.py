"""Station features attach to the native start of one authored 3D sketch path."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.inline_spatial_path import INLINE_PATH_ARCHIVE, INLINE_PATH_END
from UI.model.plane_along_path import native_path_length, resolve_path_frame, sketch_path_references
from UI.model.snapshot import load_snapshot, save_snapshot


def design(kind='line'):
    support = Feature.create('Original XY', 'datum_plane', {})
    mid = 5. * math.sqrt(.5)
    points = {'line': [[2., 4., 5.], ['run', 10., 13.]],
              'arc': [[5., 0., 3.], [0., 0., 8.], [mid, 0., 3. + mid]],
              'fit_spline': [[2., 4., 5.], [6., 8., 7.], [10., 10., 12.], [14., 14., 18.]]}[kind]
    record = {'id': 'native-authored', 'kind': kind, 'points': points}
    if kind == 'line':
        record[SPATIAL_COORDINATE_LINKS] = True
    sketch = Feature.create('Earlier embedded spatial curve', 'planar_sketch',
                            {'entities': [], 'inline_spatial_curves': [record]}, support.id)
    return FeatureGraph([support, sketch], {'run': 8.}), sketch, record


def refs_for(graph, sketch, family):
    result = graph.results[sketch.id]
    name = 'inline3d:native-authored:0'
    refs = sketch_path_references(result, sketch.id, name)
    assert refs[-1] == {'kind': INLINE_PATH_END, 'feature_id': sketch.id, 'curve': name,
                        'family': family, 'station': 'start'}, refs
    return refs


def station(kind, refs, **measure):
    return Feature.create(f'Spatial {kind} along path', f'datum_{kind}', {
        'method': f'{kind}_along_path', 'references': refs, 'path_v2': True, **measure,
    })


class InlineSpatialPathStationTest(TestCase):
    def test_exact_line_point_and_plane_follow_linked_xyz_across_versioned_reopen(self):
        graph, sketch, _ = design()
        refs = refs_for(graph, sketch, 'line')
        point, plane = (station(kind, refs, relative=.5) for kind in ('point', 'plane'))
        built = graph.inserting(len(graph.features), [point, plane])
        np.testing.assert_allclose(tuple(built.results[point.id]), (5., 7., 9.), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), (5., 7., 9.), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), np.array([6., 6., 8.]) / math.sqrt(136.))
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named spatial path.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=built)
            with ZipFile(snapshot) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], INLINE_PATH_ARCHIVE)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            manifest['version'] = INLINE_PATH_ARCHIVE - 1
            files['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(snapshot, 'w') as archive:
                for name, content in files.items():
                    archive.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'Unsupported construction archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(reopened.to_data(), built.to_data())
        reopened.set_parameters({'run': 14.})
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (8., 7., 9.), atol=1e-8)
        np.testing.assert_allclose(tuple(reopened.results[plane.id].origin), (8., 7., 9.), atol=1e-8)
        self.assertEqual(reopened.feature_step(plane.id).parameters['references'], refs)

    def test_native_spatial_arc_plane_uses_physical_distance_and_exact_tangent(self):
        graph, sketch, _ = design('arc')
        refs = refs_for(graph, sketch, 'arc')
        selected = dict(graph.results[sketch.id].inline_spatial_edges)[refs[0]['curve']]
        self.assertAlmostEqual(native_path_length(selected), 2.5 * math.pi, places=7)
        plane = station('plane', refs, distance=1.25 * math.pi)
        built = graph.inserting(len(graph.features), [plane])
        mid = 5. * math.sqrt(.5)
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), (mid, 0., 3. + mid), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), (-math.sqrt(.5), 0., math.sqrt(.5)), atol=1e-8)

    def test_open_fit_native_basis_and_strict_missing_or_replaced_witness(self):
        graph, sketch, record = design('fit_spline')
        refs = refs_for(graph, sketch, 'fit_spline')
        plane = station('plane', refs, relative=.5)
        edge = dict(graph.results[sketch.id].inline_spatial_edges)[refs[0]['curve']]
        built = graph.inserting(len(graph.features), [plane])
        world = built.results[plane.id]
        np.testing.assert_allclose(tuple(world.origin), tuple(edge.position_at(.5)), atol=1e-8)
        self.assertAlmostEqual(world.z_dir.dot(edge.tangent_at(.5)), 1., places=9)
        self.assertAlmostEqual(world.x_dir.dot(world.z_dir), 0., places=9)
        wrong_family = [refs[0], {**refs[1], 'family': 'line'}]
        with self.assertRaisesRegex(ValueError, 'family has changed'):
            resolve_path_frame(wrong_family, graph.results, graph.body_names, extended=True)
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            resolve_path_frame(refs, {}, graph.body_names, extended=True)
        with self.assertRaisesRegex(ValueError, 'invalid'):
            resolve_path_frame([refs[0], {**refs[1], 'curve': 'inline3d:fake:0'}],
                               graph.results, graph.body_names, extended=True)
        with self.assertRaises(ValueError):
            resolve_path_frame(refs, graph.results, graph.body_names, extended=False)
        split = replace(sketch, parameters={**sketch.parameters, 'inline_spatial_curves': [
            {**record, 'kind': 'line', 'points': [[2., 4., 5.], [6., 8., 7.], [10., 10., 12.]]},
        ]})
        different = graph.replacing(split)
        with self.assertRaisesRegex(ValueError, 'multiple edges'):
            sketch_path_references(different.results[sketch.id], sketch.id, refs[0]['curve'])

    def _native_path_view(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.shortcuts = []
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.update_tool_state = Mock()
        owner.report_status = Mock()
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: owner.operation_content.layout().addWidget(dialog)
        owner.shell_language = ShellLanguage(SimpleNamespace(window=owner.window))
        owner.shell_language.locale = 'Russian'
        manager = owner.action_manager = ActionManager(plotter)
        self.assertIsNotNone(app)
        return owner, manager, plotter, dispose_viewport_test_widget

    def test_native_russian_path_dialogs_preview_the_direct_3d_curve_read_only(self):
        owner, manager, plotter, dispose_viewport_test_widget = self._native_path_view()
        graph, sketch, _ = design()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        (curve_actor,) = [a for a, record in manager.sketch_curve_sources.items() if record == (sketch.id, 0)]
        manager.selected_scene_actors[curve_actor] = curve_actor.GetProperty().GetColor()
        self.assertEqual(manager.selected_sketch_operation_inputs()[1], [(sketch.id, 'inline3d:native-authored:0')])
        plotter.camera.position = (20., -20., 60.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 18.
        plotter.show(auto_close=False)
        camera, baseline = plotter.camera_position, graph.to_data()
        for show, name, kind in ((owner.open_point_along_path, 'Точка вдоль траектории', 'point'),
                                 (owner.open_plane_along_path, 'Плоскость вдоль траектории', 'plane')):
            with self.subTest(kind=kind):
                show()
                dialog = getattr(owner, 'active_operation_dialog', None)
                self.assertIsNotNone(dialog)
                self.addCleanup(dispose_viewport_test_widget, dialog)
                self.assertEqual(dialog.windowTitle(), name)
                self.assertEqual(dialog.refs[1]['kind'], INLINE_PATH_END)
                self.assertEqual(dialog.refs[1]['station'], 'start')
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                position = dialog.result_shape if kind == 'point' else dialog.result_shape.origin
                np.testing.assert_allclose(tuple(position), (5., 7., 9.), atol=1e-8)
                self.assertFalse(dialog.preview.GetPickable())
                self.assertEqual(plotter.camera_position, camera)
                dialog.reject()
                self.assertIs(manager.parametric_graph, graph)
                self.assertEqual(graph.to_data(), baseline)
                dispose_viewport_test_widget(dialog)
        self.assertFalse(manager.graph_undo)
        owner.report_status.assert_not_called()

    @staticmethod
    def _click_native_route_curve(manager, plotter, edge, extend, *, fraction=.5):
        interactor = plotter.iren.interactor
        plotter.renderer.SetWorldPoint(*edge.position_at(fraction), 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        interactor.SetEventPosition(round(x), round(y))
        interactor.SetControlKey(extend)
        try:
            manager._on_click()
        finally:
            interactor.SetControlKey(False)

    def test_native_polyline_picks_all_spans_in_any_order_and_can_commit_or_cancel(self):
        from PySide6 import QtWidgets

        from UI.model.inline_spatial_path import INLINE_CHAIN_END
        from test_inline_spatial_chain_station import SPANS, design as chain_design

        owner, manager, plotter, dispose = self._native_path_view()
        graph, sketch = chain_design()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        plotter.camera.position = (19., -22., 29.)
        plotter.camera.focal_point = (2., 4., 7.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 10.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        geometry = dict(graph.results[sketch.id].inline_spatial_edges)

        def click_curve(token, extend):
            self._click_native_route_curve(manager, plotter, geometry[token], extend)

        click_curve(SPANS[-1], False)
        click_curve(SPANS[0], True)
        self.assertEqual(manager.selected_sketch_operation_inputs()[1],
                         [(sketch.id, SPANS[2]), (sketch.id, SPANS[0])])
        owner.open_point_along_path()
        self.assertIsNone(getattr(owner, 'active_operation_dialog', None))
        self.assertIn('не целиком', owner.report_status.call_args.args[0])
        owner.report_status.reset_mock()
        click_curve(SPANS[1], True)
        click_curve('inline3d:other:route:0', True)
        owner.open_plane_along_path()
        self.assertIn('не целиком', owner.report_status.call_args.args[0])
        self.assertIsNone(getattr(owner, 'active_operation_dialog', None))
        owner.report_status.reset_mock()
        click_curve('inline3d:other:route:0', True)
        self.assertEqual(manager.selected_sketch_operation_inputs()[1],
                         [(sketch.id, token) for token in (SPANS[2], SPANS[0], SPANS[1])])

        owner.open_plane_along_path()
        panel = owner.active_operation_dialog
        self.addCleanup(dispose, panel)
        self.assertTrue(panel.chain)
        self.assertEqual(panel.windowTitle(), 'Плоскость вдоль траектории')
        self.assertEqual(panel.refs[-1]['kind'], INLINE_CHAIN_END)
        self.assertEqual(tuple(ref['curve'] for ref in panel.refs[:-1]), SPANS)
        self.assertIn('Открытая 3D-ломаная целиком, число звеньев: 3',
                      [label.text() for label in panel.findChildren(QtWidgets.QLabel)])
        self.assertAlmostEqual(panel.length, 14.)
        panel.mode.setCurrentIndex(panel.mode.findData('distance'))
        panel.distance.setValue(5.)
        self.assertIsNone(panel.candidate)
        self.assertIn('перпендикулярной касательной', panel.message.text())
        panel.distance.setValue(2.)
        self.assertIsNotNone(panel.candidate, panel.message.text())
        np.testing.assert_allclose(tuple(panel.result_shape.origin), (1., 2., 5.), atol=1e-8)
        self.assertFalse(panel.preview.GetPickable())
        panel.reject()
        dispose(panel)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

        owner.open_point_along_path()
        panel = owner.active_operation_dialog
        self.addCleanup(dispose, panel)
        self.assertEqual(panel.windowTitle(), 'Точка вдоль траектории')
        panel.mode.setCurrentIndex(panel.mode.findData('distance'))
        panel.distance.setValue(5.)
        self.assertIsNotNone(panel.candidate, panel.message.text())
        np.testing.assert_allclose(tuple(panel.result_shape), (1., 2., 8.), atol=1e-8)
        panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        dispose(panel)
        committed = manager.parametric_graph
        feature = committed.features[-1]
        self.assertEqual(feature.parameters['references'][-1]['first_curve'], SPANS[0])
        np.testing.assert_allclose(tuple(committed.results[feature.id]), (1., 2., 8.), atol=1e-8)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(plotter.camera_position, camera)
        owner.report_status.assert_not_called()

    def test_native_mixed_3d_route_marks_authored_start_and_clears_review_on_cancel_and_commit(self):
        from PySide6 import QtWidgets
        from vtk.util.numpy_support import vtk_to_numpy

        from UI.model.mixed_spatial_path import MIXED_SPATIAL_PATH_END
        from test_mixed_spatial_path_station import ELBOW, LEFT, ROUTE, TAIL, design as mixed_design

        owner, manager, plotter, dispose = self._native_path_view()
        graph, sketch = mixed_design()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        plotter.camera.position = (11., -27., 14.)
        plotter.camera.focal_point = (0., 0., 4.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 10.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        geometry = dict(graph.results[sketch.id].inline_spatial_edges)
        for token, extend in ((TAIL, False), (LEFT, True), (ELBOW, True)):
            self._click_native_route_curve(manager, plotter, geometry[token], extend)
        self.assertEqual(manager.selected_sketch_operation_inputs()[1],
                         [(sketch.id, token) for token in (TAIL, LEFT, ELBOW)])
        self._click_native_route_curve(manager, plotter, geometry['inline3d:fork:0'], True)
        owner.open_plane_along_path()
        self.assertIsNone(getattr(owner, 'active_operation_dialog', None))
        self.assertIn('в исходных направлениях', owner.report_status.call_args.args[0])
        owner.report_status.reset_mock()
        self._click_native_route_curve(manager, plotter, geometry['inline3d:fork:0'], True)

        def review(open_panel, kind):
            open_panel()
            dialog = owner.active_operation_dialog
            self.addCleanup(dispose, dialog)
            self.assertEqual(dialog.refs[-1]['kind'], MIXED_SPATIAL_PATH_END)
            self.assertEqual(tuple(ref['curve'] for ref in dialog.refs[:-1]), ROUTE)
            self.assertEqual(dialog.refs[-1]['first_curve'], LEFT)
            self.assertAlmostEqual(dialog.length, 11. + 2. * math.pi)
            self.assertIn('Открытая 3D-траектория, число звеньев: 3. Точкой отмечено начало.',
                          [label.text() for label in dialog.findChildren(QtWidgets.QLabel)])
            route, start = dialog.path_review_actor, dialog.path_review_start
            self.assertFalse(route.GetPickable())
            self.assertFalse(start.GetPickable())
            self.assertTrue(manager.highlight_renderer.HasViewProp(route))
            self.assertTrue(manager.highlight_renderer.HasViewProp(start))
            points = vtk_to_numpy(start.GetMapper().GetInput().GetPoints().GetData())
            np.testing.assert_allclose(points, [[-6., 0., 0.]], atol=1e-8)
            line = vtk_to_numpy(route.GetMapper().GetInput().GetPoints().GetData())
            np.testing.assert_allclose(line[[0, -1]], [[-6., 0., 0.], [4., 0., 9.]], atol=1e-8)
            dialog.mode.setCurrentIndex(dialog.mode.findData('distance'))
            dialog.distance.setValue(6.)
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            result = dialog.result_shape.origin if kind == 'plane' else dialog.result_shape
            np.testing.assert_allclose(tuple(result), (0., 0., 0.), atol=1e-8)
            self.assertIs(manager.parametric_graph, graph)
            return dialog, (route, start)

        dialog, markers = review(owner.open_plane_along_path, 'plane')
        dialog.reject()
        dispose(dialog)
        self.assertFalse(any(manager.highlight_renderer.HasViewProp(actor) for actor in markers))
        self.assertFalse(manager.graph_undo)
        dialog, markers = review(owner.open_point_along_path, 'point')
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        dispose(dialog)
        self.assertFalse(any(manager.highlight_renderer.HasViewProp(actor) for actor in markers))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(plotter.camera_position, camera)
        owner.report_status.assert_not_called()

    def test_native_fit_route_reviews_spline_and_preserves_plane_roll_in_timeline_edit(self):
        from PySide6 import QtWidgets
        from vtk.util.numpy_support import vtk_to_numpy

        from UI.model.mixed_spatial_path import SPLINE_SPATIAL_PATH_END
        from UI.model.plane_along_path import native_path_length
        from test_transported_spatial_path_station import FIT, LEAD, ROUTE, TAIL, design as fit_design

        owner, manager, plotter, dispose = self._native_path_view()
        graph, sketch = fit_design()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        plotter.camera.position = (11., -29., 25.)
        plotter.camera.focal_point = (4., 1., 2.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 13.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        geometry = dict(graph.results[sketch.id].inline_spatial_edges)
        for token, extend in ((FIT, False), (TAIL, True), (LEAD, True)):
            self._click_native_route_curve(manager, plotter, geometry[token], extend)
        self.assertEqual(manager.selected_sketch_operation_inputs()[1],
                         [(sketch.id, token) for token in (FIT, TAIL, LEAD)])
        owner.open_plane_along_path()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose, dialog)
        self.assertEqual(dialog.refs[-1]['kind'], SPLINE_SPATIAL_PATH_END)
        self.assertEqual(tuple(ref['curve'] for ref in dialog.refs[:-1]), ROUTE)
        reviewed_mesh = dialog.path_review_actor.GetMapper().GetInput()
        pixels = vtk_to_numpy(reviewed_mesh.GetPoints().GetData())
        self.assertGreater(len(pixels), 64)
        self.assertFalse(dialog.path_review_actor.GetPickable())
        np.testing.assert_allclose(pixels[33], tuple(geometry[FIT].position_at(.5)), atol=1e-6)
        center = native_path_length(geometry[LEAD]) + native_path_length(geometry[FIT]) * .5
        dialog.mode.setCurrentIndex(dialog.mode.findData('distance'))
        dialog.distance.setValue(center)
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        before = dialog.result_shape
        preview_actors = (dialog.path_review_actor, dialog.path_review_start)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        dispose(dialog)
        self.assertFalse(any(manager.highlight_renderer.HasViewProp(actor) for actor in preview_actors))
        self.assertEqual(len(manager.graph_undo), 1)
        committed = manager.parametric_graph
        written = committed.features[-1]
        owner.open_plane_along_path(editing=written)
        edit = owner.active_operation_dialog
        self.addCleanup(dispose, edit)
        self.assertEqual(edit.windowTitle(), 'Изменить плоскость вдоль траектории')
        self.assertEqual(edit.refs, written.parameters['references'])
        initial = edit.result_shape
        for axis in ('origin', 'x_dir', 'z_dir'):
            np.testing.assert_allclose(tuple(getattr(initial, axis)), tuple(getattr(before, axis)), atol=1.e-8)
        edit.distance.setValue(edit.distance.value() + .01)
        self.assertTrue(edit.result_shape.x_dir.dot(initial.x_dir) > .99999)
        self.assertGreater((edit.result_shape.origin - initial.origin).length, .009)
        edit.reject()
        dispose(edit)
        self.assertIs(manager.parametric_graph, committed)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(plotter.camera_position, camera)
        owner.report_status.assert_not_called()

    def test_native_open_route_end_checkbox_moves_marker_commits_and_reopens_choice(self):
        from PySide6 import QtWidgets
        from vtk.util.numpy_support import vtk_to_numpy

        from UI.model.reverse_spatial_path import REVERSE_PATH_END
        from test_mixed_spatial_path_station import ELBOW, LEFT, TAIL, design as mixed_design

        owner, manager, plotter, dispose = self._native_path_view()
        graph, sketch = mixed_design()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        plotter.camera.position = (11., -27., 14.)
        plotter.camera.focal_point = (0., 0., 4.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 10.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        geometry = dict(graph.results[sketch.id].inline_spatial_edges)
        for token, extend in ((TAIL, False), (LEFT, True), (ELBOW, True)):
            self._click_native_route_curve(manager, plotter, geometry[token], extend)

        def marker_position(marker):
            return vtk_to_numpy(marker.GetMapper().GetInput().GetPoints().GetData())[0]

        owner.open_point_along_path()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose, dialog)
        dialog.relative.setValue(0.)
        option = dialog.reverse_open
        self.assertEqual(option.text(), 'От конца 3D-траектории')
        self.assertFalse(option.isChecked())
        np.testing.assert_allclose(tuple(dialog.result_shape), (-6., 0., 0.), atol=1e-8)
        route, start = dialog.path_review_actor, dialog.path_review_start
        option.click()
        self.assertTrue(option.isChecked())
        self.assertIs(dialog.path_review_actor, route)
        self.assertIs(dialog.path_review_start, start)
        self.assertFalse(route.GetPickable() or start.GetPickable())
        np.testing.assert_allclose(marker_position(start), (4., 0., 9.), atol=1e-8)
        np.testing.assert_allclose(tuple(dialog.result_shape), (4., 0., 9.), atol=1e-8)
        self.assertEqual(dialog.refs[-1]['kind'], REVERSE_PATH_END)
        self.assertEqual(dialog.refs[-1]['reverse_from'], TAIL)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        dispose(dialog)
        self.assertFalse(manager.highlight_renderer.HasViewProp(start))
        self.assertFalse(manager.highlight_renderer.HasViewProp(route))
        committed = manager.parametric_graph
        station = committed.features[-1]
        self.assertEqual(station.parameters['references'][-1]['reverse_from'], TAIL)
        np.testing.assert_allclose(tuple(committed.results[station.id]), (4., 0., 9.), atol=1e-8)

        owner.open_point_along_path(editing=station)
        edit = owner.active_operation_dialog
        self.addCleanup(dispose, edit)
        self.assertTrue(edit.reverse_open.isChecked())
        np.testing.assert_allclose(marker_position(edit.path_review_start), (4., 0., 9.), atol=1e-8)
        edit.reverse_open.click()
        np.testing.assert_allclose(marker_position(edit.path_review_start), (-6., 0., 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(edit.result_shape), (-6., 0., 0.), atol=1e-8)
        edit.reject()
        dispose(edit)
        self.assertIs(manager.parametric_graph, committed)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(plotter.camera_position, camera)
        owner.report_status.assert_not_called()

    def test_native_single_arc_switches_original_end_and_reopens_the_choice(self):
        from PySide6 import QtWidgets
        from vtk.util.numpy_support import vtk_to_numpy

        from UI.model.reverse_spatial_path import REVERSE_SINGLE_END

        owner, manager, plotter, dispose = self._native_path_view()
        graph, sketch, _ = design('arc')
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        plotter.camera.position = (11., -27., 14.)
        plotter.camera.focal_point = (2., 0., 5.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 10.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        name, edge = graph.results[sketch.id].inline_spatial_edges[0]
        self._click_native_route_curve(manager, plotter, edge, False, fraction=.31)
        self.assertEqual(manager.selected_sketch_operation_inputs()[1], [(sketch.id, name)])

        def position(marker):
            return vtk_to_numpy(marker.GetMapper().GetInput().GetPoints().GetData())[0]

        owner.open_plane_along_path()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose, dialog)
        dialog.relative.setValue(0.)
        self.assertEqual(dialog.refs[-1]['kind'], INLINE_PATH_END)
        self.assertFalse(dialog.reverse_open.isChecked())
        np.testing.assert_allclose(position(dialog.path_review_start), (5., 0., 3.), atol=1e-8)
        np.testing.assert_allclose(tuple(dialog.result_shape.z_dir), (0., 0., 1.), atol=1e-8)
        dialog.reverse_open.click()
        self.assertEqual(dialog.refs[-1]['kind'], REVERSE_SINGLE_END)
        self.assertEqual(dialog.refs[-1]['curve'], name)
        marker = dialog.path_review_start
        self.assertFalse(marker.GetPickable())
        np.testing.assert_allclose(position(marker), (0., 0., 8.), atol=1e-8)
        np.testing.assert_allclose(tuple(dialog.result_shape.origin), (0., 0., 8.), atol=1e-8)
        np.testing.assert_allclose(tuple(dialog.result_shape.z_dir), (1., 0., 0.), atol=1e-8)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        dispose(dialog)
        self.assertFalse(manager.highlight_renderer.HasViewProp(marker))
        current = manager.parametric_graph
        written = current.features[-1]
        owner.open_plane_along_path(editing=written)
        edit = owner.active_operation_dialog
        self.addCleanup(dispose, edit)
        self.assertTrue(edit.reverse_open.isChecked())
        np.testing.assert_allclose(position(edit.path_review_start), (0., 0., 8.), atol=1e-8)
        edit.reverse_open.click()
        self.assertEqual(edit.refs[-1]['kind'], INLINE_PATH_END)
        np.testing.assert_allclose(tuple(edit.result_shape.origin), (5., 0., 3.), atol=1e-8)
        edit.reject()
        dispose(edit)
        self.assertIs(manager.parametric_graph, current)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(plotter.camera_position, camera)
        owner.report_status.assert_not_called()
