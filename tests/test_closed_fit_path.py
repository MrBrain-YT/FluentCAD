"""One reviewed authored closed Fit Point Spline across native segments."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.gp import gp_Pnt, gp_Vec
from PySide6 import QtWidgets
from scipy.integrate import quad

from UI.model.closed_fit_path import (
    CLOSED_FIT_ARCHIVE, PLANE_CLOSED_FIT, POINT_CLOSED_FIT, FitLoop, MeasuredFitLoop,
    closed_fit_reference, plane_along_closed_fit, point_along_closed_fit, resolve_closed_fit_path,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


POINTS = {'a': [5., 0.], 'b': [2., 3.], 'c': [-3., 4.], 'd': [-5., 1.],
          'e': [-1., -4.], 'f': [3., -3.]}


def graph_and_loop():
    datum = Feature.create('Hull sketch plane', 'datum_plane', {'origin': [4., 7., -3.], 'normal': [1., 2., 3.]})
    shell = Feature.create('Fit curve and construction witness', 'planar_sketch', {
        'points': POINTS, 'entities': [{'type': 'fit_spline', 'points': list(POINTS), 'fit_closed': True}],
    }, datum.id)
    graph = FeatureGraph([datum, shell], {'travel': '.23', 'roll': '35 deg'})
    tokens, edges = zip(*projectable_sketch_curves(graph.results[shell.id]))
    ref = closed_fit_reference(graph.results[shell.id], shell.id, [tokens[2]])
    return graph, datum, shell, tokens, edges, ref


def native_integral(edge, low, high):
    adaptor = edge.geom_adaptor()

    def speed(u):
        point, derivative = gp_Pnt(), gp_Vec()
        adaptor.D1(u, point, derivative)
        return derivative.Magnitude()

    return quad(speed, low, high, epsabs=1.e-10)[0]


class FitLoopGeometryTest(unittest.TestCase):
    def assert_vector(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_exact_native_distance_across_seam_and_several_segments(self):
        graph, _, _, _, edges, ref = graph_and_loop()
        path = resolve_closed_fit_path(ref, graph.results)
        first = edges[-2].geom_adaptor()
        final = edges[2].geom_adaptor()
        u=.84 * first.LastParameter() + .16 * first.FirstParameter()
        v=.38 * final.LastParameter() + .62 * final.FirstParameter()
        start = cad.Vector(first.Value(u).Coord())
        end = cad.Vector(final.Value(v).Coord())
        middle = sum(native_integral(edge, edge.geom_adaptor().FirstParameter(),
                                     edge.geom_adaptor().LastParameter()) for edge in (*edges[-1:], *edges[:2]))
        distance = native_integral(edges[-2], u, first.LastParameter()) + middle
        distance += native_integral(edges[2], final.FirstParameter(), v)
        self.assert_vector(point_along_closed_fit(path, start, 'distance', distance), end)
        self.assert_vector(point_along_closed_fit(path, end, 'distance', distance, reverse=True), start)
        self.assert_vector(plane_along_closed_fit(path, start, 'distance', distance).origin, end)

    def test_every_weld_and_periodic_seam_is_one_station_with_stable_roll(self):
        graph, _, _, _, edges, ref = graph_and_loop()
        path = resolve_closed_fit_path(ref, graph.results)
        for edge in edges:
            point = edge.position_at(0.)
            start = plane_along_closed_fit(path, point, 'relative', 0.)
            full = plane_along_closed_fit(path, point, 'relative', 1., roll=90.)
            reverse = plane_along_closed_fit(path, point, 'distance', 0., reverse=True)
            self.assert_vector(start.origin, point)
            self.assert_vector(full.origin, point)
            self.assert_vector(start.x_dir, path.frame.z_dir)
            self.assert_vector(full.x_dir, start.z_dir.cross(start.x_dir))
            self.assert_vector(reverse.z_dir, -start.z_dir)
        with self.assertRaisesRegex(ValueError, 'one full loop'):
            point_along_closed_fit(path, points := edges[0].position_at(0.), 'relative', 1.1)
        with self.assertRaisesRegex(ValueError, 'must lie'):
            point_along_closed_fit(path, points + path.frame.z_dir, 'relative', .5)

    def test_refuses_trimmed_or_missing_segments_and_explicit_incomplete_selection(self):
        graph, _, sketch, tokens, _, ref = graph_and_loop()
        sketch_result = graph.results[sketch.id]
        self.assertIsNone(closed_fit_reference(sketch_result, sketch.id, [tokens[0], tokens[1]]))
        self.assertEqual(closed_fit_reference(sketch_result, sketch.id, tokens[::-1]), ref)
        for invalid in (tokens[:-1], tokens[::-1], (*tokens[:-1], tokens[0])):
            with self.assertRaisesRegex(ValueError, 'missing, trimmed, or changed'):
                resolve_closed_fit_path({**ref, 'curves': invalid}, graph.results)
        path = resolve_closed_fit_path(ref, graph.results)
        with self.assertRaisesRegex(ValueError, 'gap'):
            MeasuredFitLoop.make(replace(path, edges=(path.edges[0].trim(.01, .99), *path.edges[1:])), plane=False)

    def test_repeated_nonadjacent_contact_is_not_a_shared_weld(self):
        # The same two endpoints form each smoothish two-edge lobe; neither
        # shared coordinate can identify which nonadjacent authored station.
        center = cad.Vector()
        side = cad.Vector(4., 0., 0.)
        points = ((center, (0, 3, 0), (4, 3, 0), side), (side, (4, -3, 0), (0, -3, 0), center),
                  (center, (0, 1, 0), (4, 1, 0), side), (side, (4, -1, 0), (0, -1, 0), center))
        loop = FitLoop(tuple(cad.Edge.make_bezier(*p) for p in points), cad.Plane.XY)
        with self.assertRaisesRegex(ValueError, 'more than one'):
            point_along_closed_fit(loop, center, 'relative', .3)


class FitLoopHistoryTest(unittest.TestCase):
    def test_named_start_and_rolled_plane_rebuild_after_source_and_archive_edit(self):
        graph, datum, sketch, _, edges, ref = graph_and_loop()
        start = {'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 'e'}
        point = Feature.create('Station', 'datum_point', {
            'method': POINT_CLOSED_FIT, 'references': [ref, start], 'relative': 'travel',
        })
        plane = Feature.create('Normal section', 'datum_plane', {
            'method': PLANE_CLOSED_FIT, 'references': [ref, start], 'relative': 'travel', 'roll': 'roll',
        })
        built = graph.inserting(len(graph.features), [point, plane])
        self.assertEqual(feature_dependencies(plane), {sketch.id})
        self.assertLess((built.results[point.id] - built.results[plane.id].origin).length, 2.e-8)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Fit loop.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            source = loaded.results[datum.id]
            loaded.set_parameters({'travel': '.61', 'roll': '90 deg'})
            changed = loaded.results[plane.id]
            self.assertLess((changed.origin - loaded.results[point.id]).length, 2.e-8)
            self.assertLess(abs(changed.x_dir.dot(source.z_dir)), 2.e-8)
            params = {**sketch.parameters, 'points': {**POINTS, 'b': [2., 3.7]}}
            loaded.edit(sketch.id, parameters=params)
            self.assertGreater((loaded.results[plane.id].origin - changed.origin).length, .005)
            prior = loaded.to_data()
            with self.assertRaisesRegex(ValueError, 'missing, trimmed, or changed'):
                loaded.edit(sketch.id, parameters={**params, 'entities': [
                    {'type': 'fit_spline', 'points': list(POINTS)},
                ]})
            self.assertEqual(prior, loaded.to_data())
            with ZipFile(file) as previous:
                records = {name: previous.read(name) for name in previous.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], CLOSED_FIT_ARCHIVE)
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, data in records.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'closed fit path construction archive'):
                load_snapshot(file)

    def test_single_visual_span_reviews_full_authored_loop_and_removes_markers_on_cancel(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.plane_along_path_dialog import PlaneAlongClosedFitDialog, PointAlongClosedFitDialog
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, sketch, tokens, edges, ref = graph_and_loop()
        mark = Feature.create('Rim start', 'datum_point', {'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': list(edges[3].position_at(.3))},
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
        before = graph.to_data()
        panels, status = [], []
        owner.report_status = status.append
        owner.show_scene_operation = lambda panel, title: panels.append(panel)
        for command, dialog, selected in ((owner.open_point_along_path, PointAlongClosedFitDialog, [tokens[3]]),
                                          (owner.open_plane_along_path, PlaneAlongClosedFitDialog, tokens[::-1])):
            manager.selected_sketch_operation_inputs = lambda: ((), tuple((sketch.id, key) for key in selected))
            command()
            self.assertTrue(panels, status)
            panel = panels.pop()
            self.addCleanup(panel.deleteLater)
            self.addCleanup(panel.reject)
            self.assertIsInstance(panel, dialog)
            self.assertIn(str(len(tokens)), panel.loop_source.text())
            actor = panel.path_review_actor
            self.assertTrue(manager.highlight_renderer.HasViewProp(actor))
            self.assertIsNone(panel.candidate)
            index = next(i for i in range(panel.target.count())
                         if (panel.target.itemData(i) or {}).get('feature_id') == mark.id)
            panel.target.setCurrentIndex(index)
            panel.reverse_loop.setChecked(True)
            self.assertIsNotNone(panel.candidate, panel.message.text())
            self.assertEqual(panel.candidate.features[-1].parameters['references'][0], ref)
            panel.reject()
            self.assertFalse(manager.highlight_renderer.HasViewProp(actor))
            self.assertEqual(before, manager.parametric_graph.to_data())
