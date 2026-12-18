"""Finite exact native path geometry, object contact and editable construction history."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.plane_along_path import (
    PATH_CHAIN, chain_object_station, native_path_length, object_station, path_chain_length, path_chain_station, plane_along_edge,
    point_along_edge, resolve_path_chain, resolve_path_frame, resolve_sketch_path_chain, sketch_chain_references,
    sketch_path_references, solid_chain_references,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    plane = Feature.create('Tilted source', 'datum_plane',
                           {'origin': [7., -4., 10.], 'x_dir': [1., 0., 0.], 'normal': [0., 1., 1.]})
    params = {'points': {'A': [0., 0.], 'B': [3., 4.], 'C': [7., -2.], 'D': [10., 0.]},
              'entities': [{'type': 'nurbs', 'points': ['A', 'B', 'C', 'D'], 'degree': 3,
                            'weights': [1., .8, 1.3, 1.], 'knots': [0., 0., 0., 0., 1., 1., 1., 1.]}]}
    sketch = Feature.create('Editable spline', 'planar_sketch', params, plane.id)
    graph = FeatureGraph([plane, sketch], {'along': 1.5})
    result = graph.results[sketch.id]
    (token, edge), = projectable_sketch_curves(result)
    refs = sketch_path_references(result, sketch.id, token)
    return plane, sketch, graph, refs, edge


class NativeConstructionPathTest(unittest.TestCase):
    def test_open_sketch_chain_uses_total_physical_length_and_declines_a_sharp_corner_plane(self):
        datum = Feature.create('Tilted support', 'datum_plane', {'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
        sketch = Feature.create('Bent path', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [4., 0.], 'c': [4., 'rise']},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, datum.id)
        graph = FeatureGraph([datum, sketch], {'rise': 6.})
        curves = projectable_sketch_curves(graph.results[sketch.id])
        refs = sketch_chain_references(graph.results[sketch.id], sketch.id, [name for name, _ in curves])
        edges, frame = resolve_sketch_path_chain(refs, graph.results)
        self.assertAlmostEqual(path_chain_length(edges), 10.)
        self.assertEqual(refs[-1]['name'], 'a')
        point = Feature.create('At bend', 'datum_point', {'method': 'point_along_path', PATH_CHAIN: True,
                               'references': refs, 'distance': 4.})
        plane = Feature.create('After bend', 'datum_plane', {'method': 'plane_along_path', PATH_CHAIN: True,
                               'references': refs, 'relative': .7})
        edited = graph.inserting(len(graph.features), [point, plane])
        np.testing.assert_allclose(tuple(edited.results[point.id]), tuple(frame.from_local_coords((4., 0., 0.))))
        self.assertAlmostEqual(edited.results[plane.id].z_dir.dot(frame.y_dir), 1.)
        self.assertAlmostEqual(edited.results[plane.id].x_dir.dot(frame.z_dir), 1.)
        with self.assertRaisesRegex(ValueError, 'sharp path corner'):
            path_chain_station(edges, frame, 'distance', 4., plane=True)
        with self.assertRaisesRegex(ValueError, 'within the selected path'):
            path_chain_station(edges, frame, 'distance', 11., plane=False)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'chain.fcad'
            save_snapshot(path, None, [], [], feature_graph=edited)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 116)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'rise': 10.})
        np.testing.assert_allclose(tuple(reopened.results[plane.id].origin),
                                   tuple(frame.from_local_coords((4., 5.8, 0.))), atol=1.e-7)
        self.assertIn(plane.id, reopened.replacing(replace(sketch, suppressed=True)).blocked)

    def test_chain_to_object_accepts_one_joint_not_a_repeated_contact_and_reopens(self):
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Bent path', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': ['first', 0.], 'c': ['first', 6.]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'first': 4.})
        curves = projectable_sketch_curves(graph.results[sketch.id])
        refs = sketch_chain_references(graph.results[sketch.id], sketch.id, [name for name, _ in curves])
        target = {'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 'b'}
        plane_step = Feature.create('After corner', 'datum_plane', {'method': 'plane_along_path', PATH_CHAIN: True,
                                    'references': [*refs, target], 'object_offset': 2.})
        point_step = Feature.create('Before corner', 'datum_point', {'method': 'point_along_path', PATH_CHAIN: True,
                                    'references': [*refs, target], 'object_offset': -1.})
        graph = graph.inserting(len(graph.features), [plane_step, point_step])
        np.testing.assert_allclose(tuple(graph.results[plane_step.id].origin), (4., 2., 0.))
        np.testing.assert_allclose(tuple(graph.results[point_step.id]), (3., 0., 0.))
        edges, _ = resolve_sketch_path_chain(refs, graph.results)
        self.assertAlmostEqual(chain_object_station(edges, cad.Vector(4., 0., 0.)), 4.)
        with self.assertRaisesRegex(ValueError, 'exactly one station'):
            chain_object_station(edges, cad.Vector(4., 0., 1.))
        crossing = (cad.Edge.make_line((-2, -2, 0), (2, 2, 0)),
                    cad.Edge.make_line((2, 2, 0), (2, -2, 0)),
                    cad.Edge.make_line((2, -2, 0), (-2, 2, 0)))
        with self.assertRaisesRegex(ValueError, 'exactly one station'):
            chain_object_station(crossing, cad.Vector(0., 0., 0.))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'chain-to-object.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 117)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'first': 5.})
        np.testing.assert_allclose(tuple(reopened.results[plane_step.id].origin), (5., 2., 0.), atol=1.e-7)
        np.testing.assert_allclose(tuple(reopened.results[point_step.id]), (4., 0., 0.), atol=1.e-7)

    def test_solid_path_keeps_one_body_start_and_planarity_through_archive(self):
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': ['width', 8., 6.]})
        graph = FeatureGraph([box], {'width': 10.})
        solid, names = graph.latest_solid, graph.body_names[box.id]
        targets = ((0., 4., 3.), (5., 0., 3.), (5., -4., 0.))
        picks = [next(i for i, edge in enumerate(solid.edges())
                      if (edge.center() - cad.Vector(*center)).length <= 1.e-7) for center in targets]
        refs = solid_chain_references(solid, box.id, names, picks[:2])
        self.assertEqual({ref['body_id'] for ref in refs}, {names[0]})
        edges, frame = resolve_path_chain(refs, graph.results, graph.body_names)
        self.assertAlmostEqual(path_chain_length(edges), 18.)
        expected = path_chain_station(edges, frame, 'distance', 3., plane=True)
        with self.assertRaisesRegex(ValueError, 'lying in one plane'):
            solid_chain_references(solid, box.id, names, picks)
        step = Feature.create('Solid chain plane', 'datum_plane', {
            'method': 'plane_along_path', PATH_CHAIN: True, 'references': refs, 'distance': 3.,
        })
        graph = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'solid-chain.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 118)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        actual = reopened.results[step.id]
        np.testing.assert_allclose(tuple(actual.origin), tuple(expected.origin), atol=1.e-8)
        np.testing.assert_allclose(tuple(actual.z_dir), tuple(expected.z_dir), atol=1.e-8)
        reopened.set_parameters({'width': 12.})
        updated, _ = resolve_path_chain(refs, reopened.results, reopened.body_names)
        self.assertAlmostEqual(path_chain_length(updated), 20.)
        self.assertIn(step.id, reopened.replacing(replace(box, suppressed=True)).blocked)

    def test_exact_signed_length_and_conic_normal_after_reversing_edge(self):
        ellipse = cad.Edge.make_ellipse(14., 6., start_angle=12., end_angle=154.)
        start = ellipse.position_at(0)
        point = ellipse.position_at(.43)
        distance = object_station(ellipse, start, point)
        self.assertAlmostEqual(distance, ellipse.length * .43, places=6)
        reverse_distance = object_station(ellipse.reversed(), start, point)
        self.assertAlmostEqual(reverse_distance, distance, places=6)
        station = distance - 1.7
        first = plane_along_edge(ellipse, start, 'distance', station, extended=True)
        other = plane_along_edge(ellipse.reversed(), start, 'distance', station, extended=True)
        np.testing.assert_allclose(tuple(first.origin), tuple(other.origin), atol=1e-8)
        np.testing.assert_allclose(tuple(first.z_dir), tuple(other.z_dir), atol=1e-8)
        self.assertAlmostEqual(abs(first.x_dir.Z), 1.)
        self.assertAlmostEqual(first.z_dir.dot(ellipse.tangent_at(station, cad.PositionMode.LENGTH)), 1.)
        self.assertAlmostEqual(object_station(ellipse, start, ellipse.position_at(1)), native_path_length(ellipse), places=9)
        with self.assertRaisesRegex(ValueError, 'exactly one station'):
            object_station(ellipse, start, point + (0., 0., 2.))

    def test_spline_normal_frame_is_tied_to_named_planar_sketch_and_rebuilds(self):
        plane, sketch, base, refs, _ = design()
        result = Feature.create('Path plane', 'datum_plane', {
            'method': 'plane_along_path', 'path_v2': True, 'references': refs, 'relative': .6,
        })
        solid_sketch = Feature.create('Dependent sketch', 'rectangle_sketch', {'width': 2., 'height': 5.}, result.id)
        extrusion = Feature.create('Downstream pad', 'extrude', {'distance': 3.}, solid_sketch.id)
        graph = base.inserting(2, [result, solid_sketch, extrusion])
        chosen = graph.results[result.id]
        path, start, frame = resolve_path_frame(refs, graph.results, graph.body_names, extended=True)
        self.assertAlmostEqual(chosen.x_dir.dot(frame.z_dir), 1.)
        self.assertAlmostEqual(chosen.z_dir.dot(path.tangent_at(path.length * .6, cad.PositionMode.LENGTH)), 1.)
        self.assertAlmostEqual(object_station(path, start, chosen.origin), native_path_length(path) * .6, places=7)
        params = base.features[-1].parameters
        params['points']['B'] = [2., 12.]
        edited = graph.replacing(replace(sketch, parameters=params))
        self.assertGreater((edited.results[result.id].origin - chosen.origin).length, .5)
        self.assertEqual(graph.body_names[extrusion.id], edited.body_names[extrusion.id])
        self.assertAlmostEqual(edited.latest_solid.volume, graph.latest_solid.volume)
        self.assertIn(result.id, graph.with_suppression([sketch.id], True).blocked)

    def test_object_extent_associative_offset_and_v43_roundtrip(self):
        _, sketch, graph, refs, edge = design()
        point = Feature.create('Exact path witness', 'datum_point',
                               {'method': 'point', 'references': [{'kind': 'coordinates',
                                                                  'point': list(edge.position_at(.4))}]})
        target = {'kind': 'datum_point', 'feature_id': point.id}
        station = Feature.create('Point after witness', 'datum_point', {'method': 'point_along_path',
                                 'references': [*refs, target], 'object_offset': 'along', 'path_v2': True})
        graph = graph.inserting(2, [point, station])
        self.assertEqual(feature_dependencies(station), {point.id, sketch.id})
        self.assertAlmostEqual(object_station(edge, edge.position_at(0), graph.results[station.id])
                               - object_station(edge, edge.position_at(0), edge.position_at(.4)), 1.5, places=7)
        second = replace(point, parameters={'method': 'point', 'references': [
                         {'kind': 'coordinates', 'point': list(edge.position_at(.7))}]})
        updated = graph.replacing(second)
        self.assertAlmostEqual(object_station(edge, edge.position_at(0), updated.results[station.id])
                               - object_station(edge, edge.position_at(0), edge.position_at(.7)), 1.5, places=7)
        with self.assertRaisesRegex(ValueError, 'exactly one station'):
            graph.replacing(replace(point, parameters={'method': 'point', 'references': [
                            {'kind': 'coordinates', 'point': list(edge.position_at(.4) + (0., 0., 7.))}]}))
        with self.assertRaisesRegex(ValueError, 'within'):
            graph.replacing(replace(station, parameters={**station.parameters, 'object_offset': 1000.}))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'path.fcad'
            save_snapshot(filename, None, [], [], feature_graph=updated)
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 43)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), updated.to_data())
            manifest['version'] = 42
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'construction data version'):
                load_snapshot(filename, include_feature_graph=True)

    def test_native_ribbon_accepts_selected_sketch_curve_and_point_pick_then_undo(self):
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtWidgets

        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from UI.model.construction_display import extended_datum_frame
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

        manager = owner.action_manager = ActionManager(plotter)
        _, sketch, graph, _, edge = design()
        world = edge.position_at(.4)
        datum = Feature.create('On the curve', 'datum_point',
                               {'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(world)}]})
        graph = graph.inserting(len(graph.features), [datum])
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        manager.set_datum_plane_visible(datum.id, True)
        curve_actor, = [actor for actor in manager.sketch_spatial_by_feature[sketch.id]
                        if actor in manager.sketch_curve_sources]
        manager.selected_scene_actors[curve_actor] = curve_actor.GetProperty().GetColor()
        plotter.camera.position = (20., -20., 60.)
        plotter.camera.focal_point = tuple(world)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 18.
        plotter.show(auto_close=False)
        camera = plotter.camera_position

        def open_and_review():
            owner.open_plane_along_path()
            dialog = owner.active_operation_dialog
            self.addCleanup(dispose_viewport_test_widget, dialog)
            self.assertTrue(dialog.extended)
            self.assertIs(manager.parametric_graph, graph)
            dialog.mode.setCurrentIndex(dialog.mode.findData('object_offset'))
            self.assertIsNone(dialog.candidate)
            dialog.pick_target.click()
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            self.assertTrue(manager.operation_scene_click(), dialog.message.text())
            self.assertEqual(dialog.target.currentData()['feature_id'], datum.id)
            self.assertTrue(dialog.offset.apply_input('along'))
            dialog.resize_display.setCurrentIndex(dialog.resize_display.findData('extended'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(dialog.preview.GetPickable())
            self.assertIsNotNone(extended_datum_frame(dialog.preview))
            self.assertEqual(plotter.camera_position, camera)
            return dialog

        dialog = open_and_review()
        dialog.reject()
        dispose_viewport_test_widget(dialog)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        dialog = open_and_review()
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        dispose_viewport_test_widget(dialog)
        new = manager.parametric_graph
        station = new.features[-1]
        self.assertEqual(station.parameters['object_offset'], 'along')
        self.assertEqual(new.datum_display_mode(station.id), 'extended')
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(plotter.camera_position, camera)
        self.assertIsNone(manager.operation_scene_click)
        owner.report_status.assert_not_called()
        app.processEvents()
