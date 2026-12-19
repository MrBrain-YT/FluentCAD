"""Perpendicular datum plane through an exact straight edge."""
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import (
    PERPENDICULAR_PLANE_AXIS, perpendicular_plane_through_axis, perpendicular_plane_through_edge,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version


class PerpendicularPlaneTest(unittest.TestCase):
    def test_oblique_support_and_orientation_stability(self):
        support = cad.Plane((7, -5, 12), z_dir=(2, 6, 3))
        edge = cad.Edge.make_line(support.from_local_coords((3, 1, 0)), support.from_local_coords((-8, 5, 0)))
        datum = perpendicular_plane_through_edge(support, edge)
        self.assertAlmostEqual(datum.z_dir.dot(support.z_dir), 0., delta=1e-9)
        for end in (0, 1):
            self.assertAlmostEqual((edge.position_at(end) - datum.origin).dot(datum.z_dir), 0., delta=1e-9)
        reversed_datum = perpendicular_plane_through_edge(support, edge.reversed())
        self.assertAlmostEqual(datum.z_dir.dot(reversed_datum.z_dir), 1.)

    def test_parallel_off_plane_crossing_and_curved_inputs_rejected(self):
        support = cad.Plane.XY
        off = cad.Edge.make_line((1, 0, 1), (8, 0, 1))
        crossing = cad.Edge.make_line((1, 0, -2), (8, 0, 3))
        for edge in (off, crossing):
            with self.assertRaisesRegex(ValueError, 'Both endpoints'):
                perpendicular_plane_through_edge(support, edge)
        with self.assertRaisesRegex(ValueError, 'straight'):
            perpendicular_plane_through_edge(support, cad.Edge.make_circle(4.))

    def test_contained_datum_axis_and_named_sketch_line_replay_and_reopen(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        support = Feature.create('Support', 'datum_plane', {})
        offset = Feature.create('Offset YZ', 'datum_plane', {'origin': ['station', 0., 0.], 'normal': [1., 0., 0.]})
        support_ref = {'kind': 'plane', 'feature_id': support.id}
        axis = Feature.create('Intersection', 'datum_axis', {'method': 'axis_two_planes',
                              'references': [support_ref, {'kind': 'plane', 'feature_id': offset.id}]})
        sketch = Feature.create('Construction sketch', 'planar_sketch', {
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'points': {'a': [2., 4.], 'b': [8., 4.]},
        }, support.id)
        graph = FeatureGraph([stock, support, offset, axis, sketch], {'station': 5.})
        (key, _), = projectable_sketch_curves(graph.results[sketch.id])
        from_axis = Feature.create('Through axis', 'datum_plane', {'method': PERPENDICULAR_PLANE_AXIS,
                                   'references': [support_ref, {'kind': 'datum_axis', 'feature_id': axis.id}]})
        from_curve = Feature.create('Through curve', 'datum_plane', {'method': PERPENDICULAR_PLANE_AXIS,
                                    'references': [support_ref, {'kind': 'sketch_curve', 'feature_id': sketch.id,
                                                                  'curve': key}]})
        graph = graph.inserting(len(graph.features), [from_axis, from_curve])
        self.assertAlmostEqual(graph.results[from_axis.id].origin.X, 5.)
        self.assertAlmostEqual(graph.results[from_curve.id].origin.Y, 4.)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'axis-perpendicular.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 115)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'station': 3.})
        self.assertAlmostEqual(restored.results[from_axis.id].origin.X, 3.)
        self.assertAlmostEqual(restored.results[from_curve.id].origin.Y, 4.)
        self.assertIn(from_axis.id, restored.replacing(replace(axis, suppressed=True)).blocked)
        for tilted in (cad.Axis((1, 2, 3), (1, 0, 0)), cad.Axis((0, 0, 0), (1, 0, 1))):
            with self.assertRaisesRegex(ValueError, 'entirely in the support'):
                perpendicular_plane_through_axis(cad.Plane.XY, tilted)

    def test_construction_command_accepts_contained_datum_axis_and_rejects_ambiguous_selection(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from UI.main.content import LayoutManager

        support = Feature.create('XY', 'datum_plane', {})
        zx = Feature.create('YZ', 'datum_plane', {'normal': [1, 0, 0]})
        axis = Feature.create('Intersection', 'datum_axis', {'method': 'axis_two_planes',
                              'references': [{'kind': 'plane', 'feature_id': step.id} for step in (support, zx)]})
        graph = FeatureGraph([support, zx, axis])
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = SimpleNamespace(parametric_graph=graph)
        owner.report_status = Mock()
        owner.add_construction_feature = Mock()
        source = {'kind': 'plane', 'feature_id': support.id}
        selected_axis = {'kind': 'datum_axis', 'feature_id': axis.id}

        with patch('UI.model.construction_geometry.selected_construction_references',
                   return_value=([], [source], [selected_axis])):
            self.assertTrue(owner.create_perpendicular_plane(graph))
        prepared, = owner.add_construction_feature.call_args.args
        self.assertEqual(prepared.parameters['method'], PERPENDICULAR_PLANE_AXIS)
        self.assertEqual(prepared.parameters['references'], [source, selected_axis])

        with patch('UI.model.construction_geometry.selected_construction_references',
                   return_value=([], [source], [selected_axis, selected_axis])):
            self.assertFalse(owner.create_perpendicular_plane(graph))
        owner.add_construction_feature.assert_called_once()

    def test_reference_plane_tilt_rebuilds_and_off_support_move_is_rejected(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        support = Feature.create('Support', 'datum_plane', {'origin': [0, 4, 3]})
        graph = FeatureGraph([stock, support])
        shape = graph.latest_solid
        index = next(i for i, edge in enumerate(shape.edges())
                     if (edge.center() - cad.Vector(0, 4, 3)).length < 1e-7)
        ref = make_reference(stock.id, shape, 'edge', index, graph.body_names[stock.id], body_frame=True)
        datum = Feature.create('Perpendicular Plane', 'datum_plane', {'method': 'perpendicular_plane',
                               'references': [{'kind': 'plane', 'feature_id': support.id}, ref]})
        saved = FeatureGraph.from_data(graph.inserting(2, [datum]).to_data())
        self.assertAlmostEqual(abs(saved.results[datum.id].z_dir.Y), 1.)
        tilted = replace(support, parameters={**support.parameters, 'normal': [0, .6, .8], 'x_dir': [1, 0, 0]})
        changed = saved.replacing(tilted)
        self.assertAlmostEqual(abs(changed.results[datum.id].z_dir.Z), .6)
        offline = replace(support, parameters={**support.parameters, 'origin': [0, 4, 4]})
        with self.assertRaisesRegex(ValueError, 'Both endpoints'):
            saved.replacing(offline)
        blocked = saved.replacing(replace(support, suppressed=True))
        self.assertIn(datum.id, blocked.blocked)
