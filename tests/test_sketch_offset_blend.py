"""Offset a live G2 connector while preserving its references and CAD exchanges."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad
import ezdxf
import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_curve_blend import add_curve_blend, make_blend_support
from UI.model.sketch_dxf import export_sketch_dxf
from UI.model.sketch_offset import detach_sketch_offset, offset_source_name
from UI.model.snapshot import load_snapshot, save_snapshot

import test_sketch_scene_constraints as viewport_fixture


def scene():
    plane = Feature.create('Plane', 'datum_plane', {})
    edges = [{'type': 'line', 'points': list(names)} for names in ('ab', 'cd')]
    sketch = Feature.create('Line supports', 'planar_sketch', {
        'entities': edges,
        'points': {'a': [-6., 0.], 'b': [-3., 0.], 'c': [3., 'height'], 'd': [6., 'height']},
    }, plane.id)
    graph = FeatureGraph([plane, sketch], {'height': 2.})
    return add_curve_blend(graph, sketch.id, [make_blend_support(edges[0], 1), make_blend_support(edges[1], 0)], 'G2'), sketch


def connector(graph, sketch):
    geometry = graph.results[sketch.id]
    (_, edge), = indexed_sketch_edges(geometry.tools[2], tuple(geometry.plane.z_dir))
    return edge


class BlendOffsetTest(unittest.TestCase):
    def assert_parallel(self, graph, sketch, expected):
        edge = connector(graph, sketch)
        output = [candidate for _, candidate in graph.results[sketch.id].offset_edges
                  if candidate.geom_type == cad.GeomType.BSPLINE]
        self.assertEqual(len(output), 1)
        bounded, = output
        self.assertLessEqual(bounded.geom_adaptor().BSpline().Degree(), 5)
        for t in np.linspace(.05, .95, 31):
            self.assertAlmostEqual(bounded.distance_to(edge.position_at(t)), expected, delta=4.e-7)

    def test_native_full_chain_follows_blend_tangent_ends_and_updates_from_parameters(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 2)])
        manager.start_sketch_offset(lambda: .3, lambda: True)
        session = manager.sketch_modifier
        self.assertEqual(len(session.selected), 3)
        self.assertEqual(len(session.preview), 2)
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        self.assert_parallel(changed, sketch, .3)
        self.assertEqual(len(changed.results[sketch.id].offset_edges), 3)
        names = [name for name, _ in changed.results[sketch.id].offset_edges]
        moved = FeatureGraph.from_data(changed.to_data(), previous=changed)
        moved.set_parameters({'height': 2.5})
        self.assert_parallel(moved, sketch, .3)
        self.assertEqual(names, [name for name, _ in moved.results[sketch.id].offset_edges])
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()

    def test_two_sided_tangent_blend_chain_is_atomic_and_uses_one_parameter(self):
        from UI.model.sketch_offset import change_sketch_offset_distance

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 2)])
        distance = [10.]
        manager.start_sketch_offset(lambda: distance[0], lambda: True, both_sides=lambda: True)
        session = manager.sketch_modifier
        self.assertEqual(len(session.selected), 3)
        self.assertEqual(len(session.preview), 1)
        self.assertFalse(session.confirm(), 'unsafe curvature must not install a single side')
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        distance[0] = .25
        session.refresh_preview()
        self.assertEqual(len(session.preview), 3)
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        entry, = changed.features[-1].parameters['offsets']
        self.assertIs(entry['regular_spline_pair'], True)
        output = changed.results[sketch.id].offset_edges
        self.assertEqual(len(output), 6)
        centerline = connector(changed, sketch)
        for side in ('plus', 'minus'):
            curves = [edge for name, edge in output if f':{side}:' in name]
            self.assertEqual(len(curves), 3)
            middle, = [curve for curve in curves if curve.geom_type == cad.GeomType.BSPLINE]
            for t in np.linspace(.05, .95, 31):
                self.assertAlmostEqual(middle.distance_to(centerline.position_at(t)), .25, delta=4.e-7)
        edited = change_sketch_offset_distance(changed, sketch.id, entry['id'], .35)
        self.assertEqual([name for name, _ in edited.results[sketch.id].offset_edges], [name for name, _ in output])
        with self.assertRaisesRegex(ValueError, 'regular'):
            change_sketch_offset_distance(changed, sketch.id, entry['id'], 100.)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()

    def test_regular_cubic_boundary_rebuilds_without_special_blend_metadata(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        curve = {'type': 'spline', 'points': ['a', 'b', 'c', 'd']}
        name = offset_source_name(curve, 0)
        sketch = Feature.create('Cubic', 'planar_sketch', {
            'entities': [curve], 'points': {'a': [-3., 0.], 'b': [-1., 1.], 'c': [1., 1.], 'd': [3., 0.]},
            'offsets': [{'id': 'cubic', 'sources': [[name, False]], 'closed': False,
                         'distance': .3, 'both_sides': True, 'regular_spline_pair': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        output = graph.results[sketch.id].offset_edges
        self.assertEqual(len(output), 2)
        self.assertTrue(all(edge.geom_adaptor().BSpline().Degree() <= 5 for _, edge in output))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'regular-cubic.fcad'
            save_snapshot(filename, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 40)

    def test_independent_curve_and_dxf_preserve_generated_representation(self):
        graph, sketch = scene()
        geometry = graph.results[sketch.id]
        name = offset_source_name(geometry.entities[2], 0)
        params = graph.features[-1].parameters
        params['offsets'] = [{'id': 'blend', 'sources': [[name, False]], 'closed': False, 'distance': .3}]
        graph.edit(sketch.id, parameters=params)
        self.assert_parallel(graph, sketch, .3)
        independent = detach_sketch_offset(graph, sketch.id, 'blend')
        old = independent.results[sketch.id].detached_edges[0][1]
        independent.set_parameters({'height': 3.})
        current = independent.results[sketch.id].detached_edges[0][1]
        for t in np.linspace(0., 1., 19):
            self.assertLess((old.position_at(t) - current.position_at(t)).length, 1.e-7)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'blend-offset.fcad'
            save_snapshot(filename, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 40)
            filename = Path(folder) / 'blend-offset.dxf'
            export_sketch_dxf(graph.results[sketch.id], filename)
            curves = [entity for entity in ezdxf.readfile(filename).modelspace() if entity.dxftype() == 'SPLINE']
            self.assertEqual(len(curves), 2)  # parent BREP degree 5 and generated fit, not a polyline
            result = curves[-1].construction_tool()
            for station in np.linspace(.05, .95, 17):
                self.assertLess(old.distance_to(cad.Vertex(*result.point(float(station)))), 1e-7)


if __name__ == '__main__':
    unittest.main()
