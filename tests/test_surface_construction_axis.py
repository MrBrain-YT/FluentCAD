"""Saved construction axes can depend on exact planar surface patches."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_support import surface_support_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import (
    SURFACE_AXIS_ARCHIVE, SURFACE_NORMAL_AXIS, SURFACE_PLANE, SURFACE_TWO_PLANES_AXIS, planar_surface_selection,
)


def design():
    first = Feature.create('Height of first patch', 'datum_plane', {'origin': [0., 0., 'lift']})
    second = Feature.create('Side patch support', 'datum_plane', {'origin': [0., 3., 0.], 'normal': [0., 1., 0.]})
    datum_point = Feature.create('Remote assembly point', 'datum_point', {
        'method': 'point', 'references': [{'kind': 'coordinates', 'point': [2., -1., 8.]}],
    })
    paths = [Feature.create(name, 'planar_sketch', {
        'points': {'a': [-5., -4.], 'b': [5., -4.], 'c': [5., 4.], 'd': [-5., 4.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, datum.id) for name, datum in (('First rim', first), ('Second rim', second))]
    base = FeatureGraph([first, second, datum_point, *paths], {'lift': '3 mm'})
    patches = [Feature.create(name, PATCH_KIND, {'profile_key': base.results[path.id].profile_keys[0]}, path.id)
               for name, path in zip(('Horizontal patch', 'Vertical patch'), paths, strict=True)]
    return base.inserting(len(base.features), patches), first, second, datum_point, tuple(patches)


def surface_ref(graph, patch):
    return {'kind': SURFACE_PLANE, 'reference': surface_support_reference(patch.id, graph.results[patch.id], 0)}


class PlanarSurfaceConstructionTest(TestCase):
    def assert_axis_on(self, graph, axis, planes):
        for plane in planes:
            for t in (0., 3., 21.):
                point = axis.position + t * axis.direction
                self.assertAlmostEqual((point - plane.origin).dot(plane.z_dir), 0., places=7)

    def test_surface_pair_keeps_both_references_updates_with_patch_and_reopens(self):
        base, first, second, _, (a, b) = design()
        axis = Feature.create('Axis through planar patches', 'datum_axis', {
            'method': SURFACE_TWO_PLANES_AXIS, 'references': [surface_ref(base, a), surface_ref(base, b)],
        })
        graph = base.inserting(len(base.features), [axis])
        self.assertEqual(feature_dependencies(axis), {a.id, b.id})
        self.assertIsNone(graph.latest_solid_id)
        self.assert_axis_on(graph, graph.results[axis.id], (graph.results[first.id], graph.results[second.id]))
        graph.set_parameters({'lift': '7 mm'})
        actual = graph.results[axis.id]
        self.assertAlmostEqual(actual.position.Z, 7.)
        self.assertAlmostEqual(actual.position.Y, 3.)
        self.assertAlmostEqual(abs(actual.direction.X), 1.)
        with TemporaryDirectory() as folder:
            old_file = Path(folder, 'Surface patches before the new axis.fcad')
            save_snapshot(old_file, None, [], [], feature_graph=base)
            with ZipFile(old_file) as saved:
                older_version = json.loads(saved.read('manifest.json'))['version']
            self.assertLess(older_version, SURFACE_AXIS_ARCHIVE)
            filename = Path(folder, 'Patch construction axis.fcad')
            save_snapshot(filename, None, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                contents = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(contents['manifest.json'])
            self.assertEqual(meta['version'], SURFACE_AXIS_ARCHIVE)
            contents['manifest.json'] = json.dumps({**meta, 'version': older_version})
            with ZipFile(filename, 'w') as saved:
                for name, data in contents.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(filename, include_feature_graph=True)
        opened.edit(a.id, suppressed=True)
        self.assertIn(axis.id, opened.blocked)
        self.assertNotIn(axis.id, opened.results)

    def test_independent_surface_normal_through_remote_point_tracks_native_plane_rotation(self):
        base, first, _, datum, (patch, _) = design()
        axis = Feature.create('Normal through point', 'datum_axis', {
            'method': SURFACE_NORMAL_AXIS, 'references': [surface_ref(base, patch),
                                                           {'kind': 'datum_point', 'feature_id': datum.id}],
        })
        graph = base.inserting(len(base.features), [axis])
        self.assertEqual(feature_dependencies(axis), {patch.id, datum.id})
        for normal in ([0., 0., 1.], [0., .6, .8], [.8, 0., .6]):
            graph.edit(first.id, parameters={**first.parameters, 'normal': normal})
            actual = graph.results[axis.id]
            np.testing.assert_allclose(tuple(actual.position), [2., -1., 8.], atol=1.e-9)
            np.testing.assert_allclose(tuple(actual.direction), tuple(graph.results[patch.id].face.normal_at()), atol=1.e-9)
            self.assertEqual(graph.feature_step(axis.id), axis)

    def test_mixed_datum_and_surface_are_exact_while_parallel_or_legacy_recipes_fail(self):
        base, first, second, _, (patch, _) = design()
        ref = surface_ref(base, patch)
        axis = Feature.create('Mixed persistent axis', 'datum_axis', {
            'method': SURFACE_TWO_PLANES_AXIS, 'references': [ref, {'kind': 'plane', 'feature_id': second.id}],
        })
        ready = base.inserting(len(base.features), [axis])
        self.assert_axis_on(ready, ready.results[axis.id], (ready.results[first.id], ready.results[second.id]))
        self.assertEqual(feature_dependencies(axis), {patch.id, second.id})
        with self.assertRaisesRegex(ValueError, 'Coincident planes'):
            base.inserting(len(base.features), [Feature.create('Repeated support', 'datum_axis', {
                'method': SURFACE_TWO_PLANES_AXIS, 'references': [ref, ref],
            })])
        with self.assertRaisesRegex(ValueError, 'planar model faces'):
            base.inserting(len(base.features), [Feature.create('Wrong archive mode', 'datum_axis', {
                'method': 'axis_two_planes', 'references': [ref, {'kind': 'plane', 'feature_id': second.id}],
            })])
        face = next(item for item in cad.Solid.make_cylinder(3., 5.).faces() if item.geom_type == cad.GeomType.CYLINDER)
        from UI.model.surface_body import SurfaceBody
        with self.assertRaisesRegex(ValueError, 'visible independent planar surface'):
            planar_surface_selection(SimpleNamespace(identity='round', native=SurfaceBody(face)))

    def test_native_ribbon_builds_both_axes_and_hiding_a_patch_invalidates_selection(self):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        native = NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        graph, _, _, datum, (a, b) = design()
        manager, view = native.manager, native.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        manager.set_datum_plane_visible(datum.id, True)
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.project_selection.select((('surface_body', a.id), ('datum', datum.id))))
        view.command_actions['axis_normal_through_point'].trigger()
        normal = manager.parametric_graph.features[-1]
        self.assertEqual(normal.parameters['method'], SURFACE_NORMAL_AXIS)
        np.testing.assert_allclose(tuple(manager.parametric_graph.results[normal.id].position), [2., -1., 8.])
        self.assertTrue(manager.project_selection.select((('surface_body', a.id), ('surface_body', b.id))))
        view.command_actions['axis_two_planes'].trigger()
        intersection = manager.parametric_graph.features[-1]
        self.assertEqual(intersection.parameters['method'], SURFACE_TWO_PLANES_AXIS)
        self.assertEqual(feature_dependencies(intersection), {a.id, b.id})
        self.assertTrue(manager.undo_solid())
        saved = manager.parametric_graph.to_data()
        self.assertTrue(manager.project_selection.select((('surface_body', a.id), ('surface_body', b.id))))
        self.assertTrue(view.set_surface_body_visibility(b.id, False))
        view.command_actions['axis_two_planes'].trigger()
        self.assertEqual(manager.parametric_graph.to_data(), saved)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
