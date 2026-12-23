"""Explicit closed sketch chains retain native analytic and spline stations."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.closed_fit_path import (
    MeasuredFitLoop, NativeFitSegment, plane_along_closed_fit, point_along_closed_fit,
)
from UI.model.closed_mixed_path import (
    CLOSED_MIXED_ARCHIVE, PLANE_CLOSED_MIXED, POINT_CLOSED_MIXED,
    closed_mixed_reference, resolve_closed_mixed_path,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def rounded_chain(*, spline=False):
    datum = Feature.create('Tilted source', 'datum_plane',
                           {'origin': [7., -4., 10.], 'x_dir': [1., 0., 0.], 'normal': [0., 1., 1.]})
    points = {'a': [0., 2.], 'b': ['span', 2.], 'c': ['span', -2.], 'd': [0., -2.],
              'm': ['span+2 mm', 0.], 'n': [-2., 0.]}
    top = {'type': 'line', 'points': ['a', 'b']}
    if spline:
        points.update(x=[1.5, 2.], y=[4., 5.], z=['span-1.5 mm', 2.])
        top = {'type': 'nurbs', 'points': ['a', 'x', 'y', 'z', 'b'], 'degree': 4,
               'knots': [0.] * 5 + [1.] * 5, 'weights': [1., .8, 1.3, .7, 1.]}
    sketch = Feature.create('Explicit native loop', 'planar_sketch', {'points': points, 'entities': [
        top, {'type': 'arc', 'points': ['b', 'c', 'm']}, {'type': 'line', 'points': ['c', 'd']},
        {'type': 'arc', 'points': ['d', 'a', 'n']},
    ]}, datum.id)
    graph = FeatureGraph([datum, sketch], {'span': '8 mm', 'travel': f'{2. * math.pi + 3.:.14g} mm'})
    result = graph.results[sketch.id]
    tokens = tuple(token for token, _ in projectable_sketch_curves(result))
    return graph, datum, sketch, tokens


class ClosedMixedPathTest(unittest.TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_native_lengths_and_reverse_across_arc_line_joint_at_tilted_pose(self):
        graph, datum, sketch, tokens = rounded_chain()
        source = graph.results[sketch.id]
        ref = closed_mixed_reference(source, sketch.id, tokens[::-1])
        self.assertEqual(ref, closed_mixed_reference(source, sketch.id, tokens))
        self.assertIsNone(closed_mixed_reference(source, sketch.id, tokens[:-1]))
        loop = resolve_closed_mixed_path(ref, graph.results)
        self.assertAlmostEqual(MeasuredFitLoop.make(loop, plane=True).length, 16. + 4. * math.pi, places=9)
        frame = graph.results[datum.id]
        start = frame.from_local_coords((8., 2., 0.))
        end = frame.from_local_coords((5., -2., 0.))
        travel = 2. * math.pi + 3.
        self.assert_point(point_along_closed_fit(loop, start, 'distance', travel), end)
        self.assert_point(point_along_closed_fit(loop, end, 'distance', travel, reverse=True), start)
        plane = plane_along_closed_fit(loop, start, 'distance', travel, roll=90.)
        self.assert_point(plane.origin, end)
        self.assert_point(plane.z_dir, -frame.x_dir)
        self.assert_point(plane.x_dir, (-frame.x_dir).cross(frame.z_dir))
        off = frame.from_local_coords((10.001, 0., 0.))
        with self.assertRaisesRegex(ValueError, 'must lie on the closed path'):
            point_along_closed_fit(loop, off, 'relative', .1)

    def test_rational_spline_and_arc_share_one_tangent_loop_without_rebuilding_curves(self):
        graph, datum, sketch, tokens = rounded_chain(spline=True)
        source = graph.results[sketch.id]
        ref = closed_mixed_reference(source, sketch.id, tokens)
        loop = resolve_closed_mixed_path(ref, graph.results)
        spline, = [edge for edge in loop.edges if edge.geom_type == cad.GeomType.BSPLINE]
        review = MeasuredFitLoop.make(loop, plane=True)
        self.assertGreater(review.length, 16. + 4. * math.pi)
        self.assertTrue(any(spline.is_same(edge) for _, edge in projectable_sketch_curves(source)))
        p = spline.position_at(.44)
        plane = plane_along_closed_fit(loop, p, 'relative', 1.)
        self.assert_point(plane.origin, p)
        self.assert_point(plane.x_dir, graph.results[datum.id].z_dir)
        with self.assertRaisesRegex(ValueError, 'orientation changed'):
            resolve_closed_mixed_path({**ref, 'reversed': [not bit for bit in ref['reversed']]}, graph.results)

    def test_polygon_can_travel_across_corners_but_no_continuous_plane_is_guessed(self):
        datum = Feature.create('Support', 'datum_plane', {})
        sketch = Feature.create('Rectangle chain', 'planar_sketch', {
            'points': {'p': [0., 0.], 'q': [4., 0.], 'r': [4., 3.], 's': [0., 3.]},
            'entities': [{'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']}],
        }, datum.id)
        graph = FeatureGraph([datum, sketch])
        source = graph.results[sketch.id]
        tokens = [token for token, _ in projectable_sketch_curves(source)]
        ref = closed_mixed_reference(source, sketch.id, tokens)
        path = resolve_closed_mixed_path(ref, graph.results)
        p = cad.Vector(0, 0, 0)
        self.assert_point(point_along_closed_fit(path, p, 'distance', 5.), cad.Vector(4, 1, 0))
        with self.assertRaisesRegex(ValueError, 'corner'):
            plane_along_closed_fit(path, p, 'relative', .15)

    def test_local_ellipse_station_keeps_finite_trim_and_native_reverse(self):
        frame = cad.Plane(origin=(7., -4., 10.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        edge = cad.Edge.make_ellipse(5., 2., frame, start_angle=325., end_angle=70.)
        segment = NativeFitSegment.from_edge(edge, analytic=True)
        a, b = segment.knots
        u = a + .63 * (b - a)
        point = cad.Vector(segment.adaptor.Value(u).Coord())
        hit, = tuple(segment.start_hits(point))
        self.assertAlmostEqual(hit, u, places=10)
        reversed_segment = NativeFitSegment.from_edge(edge.reversed(), analytic=True)
        hit_rev, = tuple(reversed_segment.start_hits(point))
        self.assertAlmostEqual(segment.station(hit) + reversed_segment.station(hit_rev), segment.length, places=9)
        self.assertEqual(list(segment.start_hits(frame.from_local_coords((-5., 0., 0.)))), [])
        self.assertAlmostEqual(segment.tangent(hit).dot(frame.z_dir), 0., places=10)

    def test_two_disjoint_closed_contours_are_not_treated_as_one_large_path(self):
        datum = Feature.create('Support', 'datum_plane', {})
        sketch = Feature.create('Two separate loops', 'planar_sketch', {
            'points': {'p': [0., 0.], 'q': [4., 0.], 'r': [4., 3.], 's': [0., 3.],
                       'u': [9., 0.], 'v': [13., 0.], 'w': [13., 3.], 'x': [9., 3.]},
            'entities': [{'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']},
                         {'type': 'line', 'points': ['u', 'v', 'w', 'x', 'u']}],
        }, datum.id)
        graph = FeatureGraph([datum, sketch])
        source = graph.results[sketch.id]
        tokens = [token for token, _ in projectable_sketch_curves(source)]
        self.assertIsNotNone(closed_mixed_reference(source, sketch.id, tokens[:4]))
        with self.assertRaisesRegex(ValueError, 'one finite closed chain'):
            closed_mixed_reference(source, sketch.id, tokens)

    def test_archive_roundtrip_keeps_native_order_and_rebuilds_after_source_span_edit(self):
        graph, datum, sketch, tokens = rounded_chain()
        ref = closed_mixed_reference(graph.results[sketch.id], sketch.id, tokens)
        start = {'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 'b'}
        point = Feature.create('Reviewed station', 'datum_point', {
            'method': POINT_CLOSED_MIXED, 'references': [ref, start], 'distance': 'travel',
        })
        plane = Feature.create('Reviewed normal', 'datum_plane', {
            'method': PLANE_CLOSED_MIXED, 'references': [ref, start], 'distance': 'travel',
        })
        candidate = graph.inserting(len(graph.features), [point, plane])
        self.assertEqual(feature_dependencies(plane), {sketch.id})
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Closed mixed path.fcad')
            save_snapshot(file, candidate.latest_solid, [], [], feature_graph=candidate)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.set_parameters({**loaded.parameters, 'span': '12 mm'})
            expected = loaded.results[datum.id].from_local_coords((9., -2., 0.))
            self.assert_point(loaded.results[point.id], expected)
            self.assert_point(loaded.results[plane.id].origin, expected)
            self.assertEqual(loaded.feature_step(plane.id).parameters['references'][0], ref)
            with ZipFile(file) as previous:
                records = {name: previous.read(name) for name in previous.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], CLOSED_MIXED_ARCHIVE)
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, data in records.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'closed sketch chain construction archive'):
                load_snapshot(file)

    def test_ribbon_reviews_explicit_closed_chain_and_retains_open_subset_command(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.plane_along_path_dialog import PlaneAlongClosedMixedDialog, PlaneAlongPathDialog
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, datum, sketch, tokens = rounded_chain()
        mark = Feature.create('Picked start', 'datum_point', {'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': list(graph.results[datum.id].from_local_coords((8., 2., 0.)))},
        ]})
        graph = graph.inserting(len(graph.features), [mark])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(plotter)
        manager.timeline_callback = lambda: None
        manager.install_parametric_graph(graph, reset_history=True)
        panels, status = [], []
        owner.report_status = status.append
        owner.show_scene_operation = lambda panel, title: panels.append(panel)
        for selection, expected in ((tokens, PlaneAlongClosedMixedDialog), (tokens[:2], PlaneAlongPathDialog)):
            manager.selected_sketch_operation_inputs = lambda: ((), tuple((sketch.id, key) for key in selection))
            owner.open_plane_along_path()
            self.assertTrue(panels, status)
            panel = panels.pop()
            self.addCleanup(panel.deleteLater)
            self.addCleanup(panel.reject)
            self.assertIs(type(panel), expected)
            if expected is PlaneAlongClosedMixedDialog:
                self.assertIsNone(panel.candidate)
                index = next(i for i in range(panel.target.count())
                             if (panel.target.itemData(i) or {}).get('feature_id') == mark.id)
                panel.target.setCurrentIndex(index)
                self.assertIsNotNone(panel.candidate, panel.message.text())
                preview = panel.path_review_actor
                panel.reject()
                self.assertFalse(manager.highlight_renderer.HasViewProp(preview))
            else:
                self.assertTrue(panel.chain)
                panel.reject()
