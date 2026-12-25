"""Contained hinges and finite edge intersections on an independent planar patch."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.snapshot import save_snapshot, load_snapshot
from UI.model.surface_construction_axis import (
    SURFACE_EDGE_CONSTRUCTION_ARCHIVE, SURFACE_EDGE_PLANE_POINT,
    SURFACE_PERPENDICULAR_PLANE, resolve_planar_surface,
)
from test_surface_construction_axis import surface_ref
from test_surface_angle_plane import add_hinge
import test_inline_spatial_surface_orientation as fixtures
import test_native_sketch_dimension_edit as native_fixture
from test_surface_mixed_planar_construction import assembly_planes


def edge_record(graph, solid, predicate):
    shape = graph.results[solid.id]
    index = next(i for i, edge in enumerate(shape.edges()) if predicate(edge))
    return make_reference(solid.id, shape, 'edge', index, graph.body_names[solid.id], body_frame=True)


def perpendicular(graph, patch, axis_ref):
    return Feature.create('Patch perpendicular guide', 'datum_plane', {
        'method': SURFACE_PERPENDICULAR_PLANE, 'references': [surface_ref(graph, patch), axis_ref],
    })


def intersection(graph, patch, edge_ref, geometry):
    return Feature.create('Edge intersection with linked patch plane', 'datum_point', {
        'method': SURFACE_EDGE_PLANE_POINT,
        'references': [edge_ref, surface_ref(graph, patch)], 'edge_type': geometry,
    })


class SurfaceEdgeConstructionTest(unittest.TestCase):
    def test_native_ribbon_perpendicular_is_exact_and_replays_the_moving_hinge(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        original, receiving, patch, *_ = fixtures.project()
        graph, hinge = add_hinge(original.before(receiving.id), patch)
        manager, view = native.manager, native.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        manager.set_datum_plane_visible(hinge.id, True)
        self.assertTrue(manager.project_selection.select((('surface_body', patch.id), ('datum', hinge.id))))
        view.command_actions['plane_perpendicular'].trigger()
        published = manager.parametric_graph
        guide = published.features[-1]
        self.assertEqual(guide.parameters['method'], SURFACE_PERPENDICULAR_PLANE)
        self.assertEqual(feature_dependencies(guide), {patch.id, hinge.id})
        self.assertEqual(len(manager.graph_undo), 1)

        rim = published.feature_step(patch.input_id)
        parent = published.feature_step(rim.input_id)
        moved = published.replacing(replace(parent, parameters={
            **parent.parameters, 'origin': [7., -3., 9.], 'normal': [.6, 0., .8], 'x_dir': [0., 1., 0.],
        }))
        actual, axis = (moved.results[item.id] for item in (guide, hinge))
        surface = resolve_planar_surface(guide.parameters['references'][0], moved.results)
        self.assertAlmostEqual(actual.z_dir.dot(surface.z_dir), 0.)
        self.assertAlmostEqual(actual.z_dir.dot(axis.direction), 0.)
        self.assertAlmostEqual((actual.origin - axis.position).cross(axis.direction).length, 0.)
        np.testing.assert_allclose(tuple(actual.x_dir), tuple(surface.z_dir), atol=1e-9)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.project_selection.select((('surface_body', patch.id), ('datum', hinge.id))))
        self.assertTrue(view.set_surface_body_visibility(patch.id, False))
        view.command_actions['plane_perpendicular'].trigger()
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_named_solid_edges_can_define_a_perpendicular_or_a_single_finite_point(self):
        base, _, _, _, floor, _, _ = assembly_planes()
        solid = Feature.create('Box for named edges', 'primitive', {
            'type': 'box', 'dimensions': [8., 6., 6.],
        })
        base = base.inserting(len(base.features), [solid])
        top = edge_record(base, solid, lambda edge: abs(edge.center().Z - 3.) < 1e-8)
        vertical = edge_record(base, solid, lambda edge: abs(edge.tangent_at(.5).Z) > .99)
        plane = perpendicular(base, floor, top)
        point = intersection(base, floor, vertical, 'LINE')
        graph = base.inserting(len(base.features), [plane, point])
        for feature in (plane, point):
            self.assertEqual(feature_dependencies(feature), {floor.id, solid.id})
        self.assertAlmostEqual(graph.results[plane.id].z_dir.Z, 0.)
        self.assertAlmostEqual(graph.results[point.id].Z, 3.)
        with self.assertRaisesRegex(ValueError, 'Both endpoints'):
            base.inserting(len(base.features), [perpendicular(base, floor, vertical)])
        with self.assertRaisesRegex(ValueError, 'stable body identity'):
            base.inserting(len(base.features), [perpendicular(base, floor, {**top, 'body_frame': False})])
        moved = base.inserting(len(base.features), [point])
        moved.set_parameters({'lift': 1.5})
        self.assertAlmostEqual(moved.results[point.id].Z, 1.5)
        self.assertAlmostEqual(moved.results[point.id].X, graph.results[point.id].X)
        with self.assertRaises(ValueError):
            moved.set_parameters({'lift': 9.})
        self.assertAlmostEqual(moved.results[point.id].Z, 1.5)

    def test_native_ribbon_point_uses_a_real_model_edge_and_the_selected_patch(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        base, _, _, _, floor, _, _ = assembly_planes()
        solid = Feature.create('Solid with a crossing edge', 'primitive', {
            'type': 'box', 'dimensions': [8., 6., 8.],
        })
        base = base.inserting(len(base.features), [solid])
        manager, view = native.manager, native.view
        manager.install_parametric_graph(base, allow_empty=True, reset_history=True)
        self.assertTrue(manager.project_selection.select((('surface_body', floor.id),)))
        picked = next(i for i, edge in enumerate(manager.current_part.edges())
                      if abs(edge.tangent_at(.5).Z) > .99)
        manager.selected_edge_indices = {picked}
        view.command_actions['point_edge_plane'].trigger()
        result = manager.parametric_graph
        point = result.features[-1]
        self.assertEqual(point.parameters['method'], SURFACE_EDGE_PLANE_POINT)
        self.assertEqual(feature_dependencies(point), {floor.id, solid.id})
        self.assertAlmostEqual(result.results[point.id].Z, 3.)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), base.to_data())

    def test_tangent_circle_intersection_refuses_two_hits_and_has_versioned_provenance(self):
        base, _, side_support, _, _, side, _ = assembly_planes()
        solid = Feature.create('Cylinder with a circular edge', 'primitive', {
            'type': 'cylinder', 'dimensions': [3., 8.],
        })
        base = base.inserting(len(base.features), [solid])
        shape = base.results[solid.id]
        edge_ref = edge_record(base, solid, lambda edge: edge.geom_type.name == 'CIRCLE')
        index = resolve_reference(edge_ref, shape, solid.id, body_names=base.body_names[solid.id])
        z = shape.edges()[index].center().Z
        point = intersection(base, side, edge_ref, 'CIRCLE')
        built = base.inserting(len(base.features), [point])
        np.testing.assert_allclose(tuple(built.results[point.id]), [0., 3., z], atol=1e-7)
        with self.assertRaises(ValueError):
            built.replacing(replace(side_support, parameters={**side_support.parameters, 'origin': [0., 1., 0.]}))
        with self.assertRaisesRegex(ValueError, 'original intersection type'):
            built.replacing(replace(point, parameters={**point.parameters, 'edge_type': 'LINE'}))
        parked = built.with_suppression([side.id], True)
        self.assertIn(point.id, parked.blocked)
        with TemporaryDirectory() as folder:
            old, new = (Path(folder, name) for name in ('sources.fcad', 'circular touch.fcad'))
            save_snapshot(old, base.latest_solid, [], [], feature_graph=base)
            save_snapshot(new, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(load_snapshot(new, include_feature_graph=True)[-1].to_data(), built.to_data())
            with ZipFile(old) as saved:
                older = json.loads(saved.read('manifest.json'))['version']
            with ZipFile(new) as saved:
                entries = {key: saved.read(key) for key in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SURFACE_EDGE_CONSTRUCTION_ARCHIVE)
            with ZipFile(new, 'w') as saved:
                for key, value in entries.items():
                    saved.writestr(key, json.dumps({**meta, 'version': older}) if key == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(new, include_feature_graph=True)
