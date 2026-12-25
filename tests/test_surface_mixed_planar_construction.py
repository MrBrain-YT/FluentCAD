"""Halfway planes and three-plane points with bounded independent surface sources."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import (
    SURFACE_MIDPLANE, SURFACE_PLANE, SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE, SURFACE_THREE_PLANES_POINT,
    resolve_planar_surface,
)
import test_native_sketch_dimension_edit as native_fixture
from test_surface_construction_axis import design, surface_ref


def plane_ref(feature):
    return {'kind': 'plane', 'feature_id': feature.id}


def assembly_planes():
    graph, first, side_support, _, (floor, side) = design()
    roof_support = Feature.create('Opposite roof plane', 'datum_plane', {
        'origin': [0., 0., 9.], 'normal': [0., 0., -1.], 'x_dir': [0., 1., 0.],
    })
    floor_outline = graph.feature_step(floor.input_id)
    roof_outline = Feature.create('Roof outline', 'planar_sketch', floor_outline.parameters, roof_support.id)
    station = Feature.create('Assembly X station', 'datum_plane', {'origin': [2., 0., 0.], 'normal': [1., 0., 0.]})
    graph = graph.inserting(len(graph.features), [roof_support, roof_outline, station])
    roof = Feature.create('Independent roof skin', PATCH_KIND,
                          {'profile_key': graph.results[roof_outline.id].profile_keys[0]}, roof_outline.id)
    return graph.inserting(len(graph.features), [roof]), first, side_support, station, floor, side, roof


def construct(kind, method, *references):
    return Feature.create('Linked construction', kind, {'method': method, 'references': list(references)})


class MixedPlanarConstructionTest(unittest.TestCase):
    def assert_signed_station(self, plane, support, expected):
        self.assertAlmostEqual((plane.origin - support.origin).dot(support.z_dir), expected)

    def test_midplane_uses_antiparallel_planes_and_preserves_a_dependent_sketch(self):
        base, first, _, _, floor, _, roof = assembly_planes()
        floor_ref, roof_ref = surface_ref(base, floor), surface_ref(base, roof)
        median = construct('datum_plane', SURFACE_MIDPLANE, floor_ref, roof_ref)
        profile = Feature.create('Panel layout', 'rectangle_sketch', {'width': 2., 'height': 3.}, median.id)
        graph = base.inserting(len(base.features), [median, profile])
        self.assertEqual(feature_dependencies(median), {floor.id, roof.id})
        fixed = resolve_planar_surface(roof_ref, graph.results)
        self.assertAlmostEqual(fixed.z_dir.Z, -1.)
        self.assertAlmostEqual(graph.results[median.id].origin.Z, 6.)
        graph.set_parameters({'lift': '5 mm'})
        median_plane = graph.results[median.id]
        basis = resolve_planar_surface(floor_ref, graph.results)
        self.assert_signed_station(median_plane, basis, 2.)
        self.assert_signed_station(median_plane, fixed, 2.)
        np.testing.assert_allclose(tuple(median_plane.x_dir), tuple(basis.x_dir), atol=1e-10)
        np.testing.assert_allclose(tuple(graph.results[profile.id].center()), tuple(median_plane.origin), atol=1e-8)
        self.assertAlmostEqual(graph.results[profile.id].area, 6.)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            graph.replacing(replace(first, parameters={**first.parameters, 'normal': [1.e-5, 0., 1.]}))
        self.assertAlmostEqual(graph.results[median.id].origin.Z, 7.)
        parked = graph.with_suppression([floor.id], True)
        self.assertTrue({median.id, profile.id}.issubset(parked.blocked))

    def test_exact_triple_with_a_real_solid_face_keeps_all_three_inputs(self):
        base, _, side_support, _, floor, side, _ = assembly_planes()
        support = Feature.create('Solid with named X position', 'primitive', {
            'type': 'box', 'dimensions': [4., 7., 8.], 'position': ['edge_x', -1., 0.],
        })
        base.set_parameters({'lift': '3 mm', 'edge_x': '11 mm'})
        base = base.inserting(len(base.features), [support])
        solid = base.results[support.id]
        face_index = next(i for i, face in enumerate(solid.faces()) if face.normal_at().X > .99)
        record = make_reference(support.id, solid, 'face', face_index, base.body_names[support.id], body_frame=True)
        self.assertTrue(record['body_frame'])
        point = construct('datum_point', SURFACE_THREE_PLANES_POINT, surface_ref(base, floor),
                          surface_ref(base, side), {'kind': 'face', 'reference': record})
        graph = base.inserting(len(base.features), [point])
        self.assertEqual(feature_dependencies(point), {floor.id, side.id, support.id})
        prior = graph.results[point.id]
        self.assertAlmostEqual(prior.Y, 3.)
        self.assertAlmostEqual(prior.Z, 3.)
        graph.set_parameters({'lift': '5 mm', 'edge_x': '13 mm'})
        after = graph.results[point.id]
        self.assertAlmostEqual(after.X - prior.X, 2.)
        self.assertAlmostEqual(after.Z - prior.Z, 2.)
        graph.edit(side_support.id, parameters={**side_support.parameters, 'normal': [.6, .8, 0.]})
        tilted = graph.results[point.id]
        self.assertAlmostEqual(tilted.X, after.X)
        self.assertAlmostEqual(tilted.Z, 5.)
        self.assertAlmostEqual(.6 * tilted.X + .8 * (tilted.Y - 3.), 0.)
        parked = graph.with_suppression([support.id], True)
        self.assertIn(point.id, parked.blocked)
        self.assertNotIn(point.id, parked.results)

    def test_no_downgrade_and_only_live_non_singular_supports(self):
        base, first, _, station, floor, side, roof = assembly_planes()
        a, b, c = (surface_ref(base, part) for part in (floor, side, roof))
        cases = (
            (construct('datum_plane', SURFACE_MIDPLANE, a, plane_ref(first)), 'already coincide'),
            (construct('datum_point', SURFACE_THREE_PLANES_POINT, a, b, c), 'one stable intersection'),
            (construct('datum_point', SURFACE_THREE_PLANES_POINT, a, b,
                       {'kind': 'face', 'reference': {'feature_id': floor.id}}), 'stable body identity'),
            (construct('datum_point', 'point_three_planes', a, b, plane_ref(station)), 'planar model faces'),
        )
        for operation, issue in cases:
            with self.subTest(operation=operation.parameters), self.assertRaisesRegex(ValueError, issue):
                base.inserting(len(base.features), [operation])
        midpoint = construct('datum_plane', SURFACE_MIDPLANE, a, c)
        point = construct('datum_point', SURFACE_THREE_PLANES_POINT, plane_ref(midpoint), b, plane_ref(station))
        graph = base.inserting(len(base.features), [midpoint, point])
        with TemporaryDirectory() as temp:
            original, archive = (Path(temp, filename) for filename in ('source only.fcad', 'constructions.fcad'))
            save_snapshot(original, None, [], [], feature_graph=base)
            save_snapshot(archive, None, [], [], feature_graph=graph)
            opened = load_snapshot(archive, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            np.testing.assert_allclose(tuple(opened.results[point.id]), [2., 3., 6.], atol=1e-8)
            with ZipFile(original) as saved:
                older = json.loads(saved.read('manifest.json'))['version']
            with ZipFile(archive) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE)
            with ZipFile(archive, 'w') as saved:
                for name, value in entries.items():
                    saved.writestr(name, json.dumps({**meta, 'version': older}) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(archive, include_feature_graph=True)

    def test_native_ribbon_mixed_midplane_and_triple_keep_independent_undo_entries(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        graph, first, _, station, floor, side, roof = assembly_planes()
        manager, view = native.manager, native.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        manager.set_datum_plane_visible(station.id, True)
        manager.set_datum_plane_visible(first.id, True)
        view.command_actions['plane_midplane'].trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertTrue(manager.project_selection.select((('surface_body', floor.id), ('surface_body', roof.id))))
        self.assertTrue(view.set_surface_body_visibility(roof.id, False))
        view.command_actions['plane_midplane'].trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(view.set_surface_body_visibility(roof.id, True))
        self.assertTrue(manager.project_selection.select((('surface_body', floor.id), ('surface_body', roof.id))))
        view.command_actions['plane_midplane'].trigger()
        mid_graph = manager.parametric_graph
        median = mid_graph.features[-1]
        self.assertEqual(median.parameters['method'], SURFACE_MIDPLANE)
        self.assertEqual(feature_dependencies(median), {floor.id, roof.id})
        self.assertTrue(manager.project_selection.select(
            (('datum', median.id), ('surface_body', side.id), ('datum', station.id))))
        view.command_actions['point_three_planes'].trigger()
        point_graph = manager.parametric_graph
        point = point_graph.features[-1]
        self.assertEqual(point.parameters['method'], SURFACE_THREE_PLANES_POINT)
        self.assertEqual([ref['kind'] for ref in point.parameters['references']].count(SURFACE_PLANE), 1)
        np.testing.assert_allclose(tuple(point_graph.results[point.id]), [2., 3., 6.], atol=1e-8)
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), mid_graph.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
