"""Finite exact elliptical parallels preserve the OCCT curve and v40 history."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import ezdxf
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Pnt, gp_Vec
from PySide6 import QtWidgets

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_dxf import export_sketch_dxf
from UI.model.sketch_offset import (
    build_offset_sides, change_sketch_offset_distance, detach_sketch_offset, offset_source_name,
)
from UI.model.sketch_offset_ellipse import is_exact_ellipse_offset
from UI.model.snapshot import load_snapshot, save_snapshot


def scene(*, closed=True, paired=False, tilted=True, offset=True):
    plane = Feature.create('Plane', 'datum_plane', {'origin': [7., 13., -3.], 'normal': [0., 1., 0.]} if tilted else {})
    ellipse = {'type': 'ellipse', 'center': 'o', 'radius_x': 2., 'radius_y': 5.,
               'rotation': 23., 'is_closed': closed, 'construction': True}
    if not closed:
        ellipse.update(start_angle=307., end_angle=567.)
    params = {'points': {'o': [1.5, 2.]}, 'entities': [ellipse]}
    if offset:
        params['offsets'] = [{'id': 'oval', 'sources': [[offset_source_name(ellipse, 0), False]],
                             'distance': 'gap', 'closed': closed, 'both_sides': paired,
                             'match_topology': True, 'exact_ellipse': True}]
    sketch = Feature.create('Sketch', 'planar_sketch', params, plane.id)
    return FeatureGraph([plane, sketch], {'gap': .3}), sketch


def face_area(face):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props, 1e-10, False)
    return props.Mass()


class ExactEllipseOffsetTest(unittest.TestCase):
    def assert_parallel(self, source, result, signed_left, normal):
        original, first, last = native_curve(source)
        parallel, pfirst, plast = native_curve(result)
        self.assertTrue(is_exact_ellipse_offset(result))
        self.assertEqual(source.is_closed, result.is_closed)
        self.assertEqual(source.is_forward, result.is_forward)
        self.assertAlmostEqual(first, pfirst, places=10)
        self.assertAlmostEqual(last, plast, places=10)
        for t in np.linspace(pfirst, plast, 43):
            point, tangent = gp_Pnt(), gp_Vec()
            original.D1(float(t), point, tangent)
            head = np.asarray(tangent.Coord()) * (1 if source.is_forward else -1)
            direction = np.cross(normal, head)
            actual = np.asarray(parallel.Value(float(t)).Coord()) - point.Coord()
            np.testing.assert_allclose(actual, signed_left * direction / np.linalg.norm(direction), atol=1e-8)

    def test_exact_native_open_major_arc_respects_direction_and_both_sides(self):
        graph, sketch = scene(closed=False, paired=True)
        resolved = graph.results[sketch.id]
        ((_, source),) = indexed_sketch_edges(resolved.tools[0], tuple(resolved.plane.z_dir))
        normal = tuple(resolved.plane.z_dir)
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                offsets = build_offset_sides(resolved.plane, {'e': source}, [['e', reverse]], .3, False,
                                             both_sides=True, match_topology=True, exact_ellipse=True)
                basis = source.reversed() if reverse else source
                for (side, ((edge,),)), expected in zip(offsets, (.3, -.3)):
                    self.assert_parallel(basis, edge, expected, normal)

    def test_closed_profile_uses_true_offset_area_and_parameter_keeps_identity(self):
        graph, sketch = scene()
        resolved = graph.results[sketch.id]
        ((_, source),) = indexed_sketch_edges(resolved.tools[0], tuple(resolved.plane.z_dir))
        perimeter = GCPnts_AbscissaPoint.Length_s(source.geom_adaptor(), 1e-10)
        changed = change_sketch_offset_distance(graph, sketch.id, 'oval', 'gap + 0.2')
        result = changed.results[sketch.id]
        self.assertTrue(is_exact_ellipse_offset(result.offset_edges[0][1]))
        self.assertEqual(resolved.profile_keys, result.profile_keys)
        self.assertAlmostEqual(face_area(result.profiles[0]), 10 * math.pi + .5 * perimeter + .25 * math.pi,
                               delta=2e-6)
        profile, = result.profile_keys
        solid = Feature.create('Existing solid', 'extrude', {'distance': 2., 'profile_key': profile}, sketch.id)
        combined = FeatureGraph([*changed.features, solid], changed.parameters, previous=changed)
        later = change_sketch_offset_distance(combined, sketch.id, 'oval', .6)
        self.assertEqual(later.features[-1].parameters['profile_key'], profile)
        self.assertGreater(later.latest_solid.volume, combined.latest_solid.volume)

    def test_inward_cusp_rejected_atomically_and_flag_is_strict(self):
        graph, sketch = scene(paired=True)
        original = graph.to_data()
        for value in (.8, 1., -.2):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'cusp|positive'):
                change_sketch_offset_distance(graph, sketch.id, 'oval', value)
            self.assertEqual(graph.to_data(), original)
        value = sketch.parameters
        value['offsets'][0]['exact_ellipse'] = 'true'
        with self.assertRaisesRegex(ValueError, 'flag'):
            graph.edit(sketch.id, parameters=value)
        self.assertEqual(graph.to_data(), original)

    def test_detach_keeps_exact_geometry_and_snapshot_cannot_downgrade(self):
        graph, sketch = scene(paired=True)
        detached = detach_sketch_offset(graph, sketch.id, 'oval')
        resolved, result = graph.results[sketch.id], detached.results[sketch.id]
        self.assertEqual(resolved.profile_keys, result.profile_keys)
        self.assertEqual(result.offset_edges, ())
        self.assertEqual([name for name, _ in resolved.offset_edges], [name for name, _ in result.detached_edges])
        item, = detached.features[-1].parameters['detached_links']
        self.assertIs(item['geometry']['exact_ellipse'], True)
        detached.set_parameters({'gap': .55})
        self.assertEqual([round(edge.length, 8) for _, edge in detached.results[sketch.id].detached_edges],
                         [round(edge.length, 8) for _, edge in resolved.offset_edges])
        with TemporaryDirectory() as folder:
            for index, value in enumerate((graph, detached)):
                path = Path(folder) / f'offset-{index}.fcad'
                save_snapshot(path, None, [], [], feature_graph=value)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(value.to_data(), reopened.to_data())
                with ZipFile(path) as archive:
                    contents = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'], 40)
                manifest['version'] = 39
                contents['manifest.json'] = json.dumps(manifest)
                with ZipFile(path, 'w') as archive:
                    for name, content in contents.items():
                        archive.writestr(name, content)
                with self.assertRaisesRegex(ValueError, 'exact elliptical offset data version'):
                    load_snapshot(path, include_feature_graph=True)

    def test_redo_and_dirty_sketch_gate_without_an_active_v40_feature(self):
        plain, sketch = scene(offset=False, paired=True)
        graph, _ = scene(paired=True)
        # Reuse the same sketch/datum IDs so the saved dirty draft is a real
        # edit of the currently open sketch, not a document substitute.
        params = plain.features[-1].parameters
        params['offsets'] = graph.features[-1].parameters['offsets']
        result = FeatureGraph.from_data(plain.to_data(), previous=plain)
        result.edit(sketch.id, parameters=params)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'offset-history.fcad'
            for mode in ('undo', 'redo', 'draft'):
                with self.subTest(mode=mode):
                    history = {key: [result.to_data()] if mode == key else [] for key in ('undo', 'redo')}
                    draft = {'graph': result.to_data(), 'sketch_id': sketch.id, 'is_new': False} if mode == 'draft' else None
                    save_snapshot(filename, None, [], [], feature_graph=plain, graph_history=history, sketch_draft=draft)
                    with ZipFile(filename) as archive:
                        manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual(manifest['version'], 40)
                    restored = load_snapshot(filename, include_feature_graph=True, include_graph_history=True,
                                             include_sketch_draft=True)
                    self.assertTrue(restored)

    def test_dxf_conversion_preserves_closed_and_open_curve_within_exchange_tolerance(self):
        for closed in (False, True):
            with self.subTest(closed=closed), TemporaryDirectory() as folder:
                graph, sketch = scene(closed=closed, paired=True)
                original = graph.to_data()
                resolved = graph.results[sketch.id]
                path = Path(folder) / 'offset.dxf'
                export_sketch_dxf(resolved, path)
                contents = list(ezdxf.readfile(path).modelspace().query('SPLINE'))
                self.assertEqual(len(contents), 2)
                for output, (_, edge) in zip(contents, resolved.offset_edges):
                    self.assertEqual(bool(output.dxf.flags & output.CLOSED), closed)
                    spline = output.construction_tool()
                    for t in np.linspace(0.01, .99, 17):
                        local = spline.point(float(t))
                        point = resolved.plane.from_local_coords(tuple(local))
                        self.assertLess(edge.distance_to(cad.Vertex(*point)), 2e-7)
                self.assertEqual(graph.to_data(), original)

    def test_native_tool_applies_native_both_sides_with_match_topology(self):
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene(closed=False, tilted=False, offset=False)
        manager, _ = SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_offset(lambda: .3, lambda: True, both_sides=lambda: True, match_topology=lambda: True)
        session = manager.sketch_modifier
        self.assertEqual(len(session.preview), 3)
        self.assertTrue(session.confirm())
        modified = manager.history_edit_graph
        self.assertIs(modified.features[-1].parameters['offsets'][0]['exact_ellipse'], True)
        self.assertTrue(all(is_exact_ellipse_offset(edge) for _, edge in modified.results[sketch.id].offset_edges))
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
