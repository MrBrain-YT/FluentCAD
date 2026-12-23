"""Directed station and normal plane on a native periodic spline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets
from scipy.integrate import quad

from UI.model.closed_conic_path import (
    POINT_CLOSED_PATH, closed_body_conic_reference, closed_named_conic_reference,
)
from UI.model.closed_spline_path import (
    CLOSED_SPLINE_ARCHIVE, PLANE_CLOSED_SPLINE, POINT_CLOSED_SPLINE,
    is_closed_spline, plane_along_closed_spline, point_along_closed_spline,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


POINTS = ((5., 0.), (2., 3.), (-3., 4.), (-5., 1.), (-1., -4.), (3., -3.))


def loop():
    return cad.Edge.make_spline([(*p, 0.) for p in POINTS], periodic=True)


def graph_and_path():
    root = Feature.create('Section datum', 'datum_plane', {'origin': [4., 7., -3.], 'normal': [1., 2., 3.]})
    points = {f'p{i}': list(point) for i, point in enumerate(POINTS)}
    sketch = Feature.create('Named rim', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'periodic_nurbs', 'points': list(points), 'degree': 3,
                                       'weights': [1., .8, 1.2, 1., .9, 1.1]}],
    }, root.id)
    graph = FeatureGraph([root, sketch], {'fraction': '.2', 'spin': '20 deg'})
    token, edge = next((name, e) for name, e in projectable_sketch_curves(graph.results[sketch.id])
                       if is_closed_spline(e))
    base = closed_named_conic_reference(graph.results[sketch.id], sketch.id, token, accepts=is_closed_spline)
    datum = Feature.create('Rim mark', 'datum_point', {
        'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(edge.position_at(.76))}],
    })
    graph = graph.inserting(len(graph.features), [datum])
    start = {'kind': 'datum_point', 'feature_id': datum.id}
    return graph, datum, sketch, token, edge, [base, start]


class ClosedSplinePathGeometryTest(unittest.TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_native_distance_uses_arc_length_and_not_parameter_fraction(self):
        edge = loop()
        adaptor = edge.geom_adaptor()
        from OCP.gp import gp_Pnt, gp_Vec

        first, last = adaptor.FirstParameter(), adaptor.LastParameter()
        start = first + .83 * (last - first)
        target = first + .16 * (last - first)

        def speed(t):
            p, v = gp_Pnt(), gp_Vec()
            adaptor.D1(t, p, v)
            return v.Magnitude()

        travel = quad(speed, start, last, epsabs=1.e-10)[0] + quad(speed, first, target, epsabs=1.e-10)[0]
        anchor = cad.Vector(adaptor.Value(start).Coord())
        expected = cad.Vector(adaptor.Value(target).Coord())
        self.assert_point(point_along_closed_spline(edge, anchor, 'distance', travel), expected)
        self.assert_point(point_along_closed_spline(edge.reversed(), anchor, 'distance', travel, reverse=True), expected)
        self.assert_point(point_along_closed_spline(edge, expected, 'distance', travel, reverse=True), anchor)

    def test_seam_full_turn_and_normal_roll_commute_with_rigid_pose(self):
        source = loop()
        pose = cad.Pos(7., -9., 4.) * cad.Rot(23., -17., 49.)
        edge = source.moved(pose)
        anchor = edge.position_at(0.)
        x = plane_along_closed_spline(edge, anchor, 'relative', 0.)
        y = plane_along_closed_spline(edge, anchor, 'relative', 1., roll=90.)
        back = plane_along_closed_spline(edge, anchor, 'relative', 0., reverse=True)
        self.assert_point(x.origin, anchor)
        self.assert_point(y.origin, anchor)
        self.assert_point(x.z_dir, y.z_dir)
        self.assert_point(y.x_dir, x.z_dir.cross(x.x_dir))
        self.assert_point(back.z_dir, -x.z_dir)
        self.assert_point(back.x_dir, x.x_dir)
        target = edge.position_at(.2)
        direct = plane_along_closed_spline(edge, anchor, 'relative', .2)
        split = plane_along_closed_spline(edge, target, 'relative', 0.)
        self.assert_point(direct.origin, target)
        self.assert_point(direct.z_dir, split.z_dir)

    def test_does_not_guess_at_off_curve_overlong_or_ambiguous_starts(self):
        edge = loop()
        with self.assertRaisesRegex(ValueError, 'start point must lie'):
            point_along_closed_spline(edge, cad.Vector(5., 0., .001), 'relative', .1)
        with self.assertRaisesRegex(ValueError, 'one full loop'):
            point_along_closed_spline(edge, edge.position_at(0.), 'relative', 1.001)
        crossing = cad.Edge.make_spline([(0, 0, 0), (3, 3, 0), (5, 0, 0), (3, -3, 0),
                                         (0, 0, 0), (-3, 3, 0), (-5, 0, 0), (-3, -3, 0)], periodic=True)
        with self.assertRaisesRegex(ValueError, 'more than one'):
            point_along_closed_spline(crossing, cad.Vector(), 'relative', .1)

    def test_clamped_corner_preserves_point_but_refuses_a_plane_across_the_seam(self):
        from UI.model.nurbs import nurbs_edge

        closed = nurbs_edge([(0., 0., 0.), (4., 0., 0.), (5., 4., 0.),
                             (0., 6., 0.), (0., 0., 0.)], 2,
                            [0., 0., 0., 1., 2., 3., 3., 3.], [1.] * 5)
        self.assertTrue(is_closed_spline(closed))
        start = cad.Vector()
        self.assert_point(point_along_closed_spline(closed, start, 'relative', 0.), start)
        self.assert_point(point_along_closed_spline(closed, start, 'relative', 1.), start)
        with self.assertRaisesRegex(ValueError, 'seam has no common tangent'):
            plane_along_closed_spline(closed, start, 'relative', .4)
        with self.assertRaisesRegex(ValueError, 'complete closed'):
            point_along_closed_spline(closed.trim(.1, .9), start, 'relative', .4)

    def test_nonplanar_loop_can_place_a_point_but_not_a_coherent_plane(self):
        edge = cad.Edge.make_spline([(5, 0, 0), (2, 3, 2), (-3, 4, 0), (-5, 1, -3),
                                     (-1, -4, 0), (3, -3, 2)], periodic=True)
        start = edge.position_at(0.)
        placement = point_along_closed_spline(edge, start, 'relative', .11)
        self.assertLess((placement - edge.position_at(.11)).length, 2.e-7)
        with self.assertRaisesRegex(ValueError, 'native planar'):
            plane_along_closed_spline(edge, start, 'relative', .11)


class ClosedSplinePathHistoryTest(unittest.TestCase):
    def test_saved_point_and_plane_share_stable_sketch_refs_and_require_new_archive(self):
        graph, datum, sketch, _, edge, refs = graph_and_path()
        point = Feature.create('Rim station', 'datum_point', {
            'method': POINT_CLOSED_SPLINE, 'references': refs, 'relative': 'fraction',
        })
        plane = Feature.create('Section at rim station', 'datum_plane', {
            'method': PLANE_CLOSED_SPLINE, 'references': refs, 'relative': 'fraction', 'roll': 'spin',
        })
        with self.assertRaisesRegex(ValueError, 'closed circular or elliptical'):
            graph.inserting(len(graph.features), [Feature.create('Old strict recipe', 'datum_point', {
                **point.parameters, 'method': POINT_CLOSED_PATH,
            })])
        installed = graph.inserting(len(graph.features), [point, plane])
        self.assertEqual(feature_dependencies(point), {sketch.id, datum.id})
        self.assertEqual(feature_dependencies(plane), {sketch.id, datum.id})
        for result in (installed.results[point.id], installed.results[plane.id].origin):
            self.assertLess(edge.distance_to(cad.Vertex(result)), 1.e-7)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Periodic section.fcad')
            save_snapshot(file, installed.latest_solid, [], [], feature_graph=installed)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.set_parameters({'fraction': '.7', 'spin': '90 deg'})
            changed = loaded.results[point.id]
            self.assertGreater((changed - installed.results[point.id]).length, 1.)
            self.assertLess((changed - loaded.results[plane.id].origin).length, 1.e-8)
            start = loaded.results[datum.id]
            baseline = plane_along_closed_spline(edge, start, 'relative', .7)
            self.assertLess((loaded.results[plane.id].x_dir - baseline.z_dir.cross(baseline.x_dir)).length, 1.e-8)
            with ZipFile(file) as zip_in:
                records = {name: zip_in.read(name) for name in zip_in.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], CLOSED_SPLINE_ARCHIVE)
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as zip_out:
                for name, data in records.items():
                    zip_out.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'closed spline path construction archive'):
                load_snapshot(file)

    def test_solid_native_rim_is_body_pinned_and_not_replaced_by_the_sketch(self):
        graph, datum, sketch, _, sketch_edge, _ = graph_and_path()
        extrude = Feature.create('Rim stock', 'extrude', {'distance': 8.}, sketch.id)
        built = graph.inserting(len(graph.features), [extrude])
        body = built.latest_solid
        start = built.results[datum.id]
        choices = [(index, edge) for index, edge in enumerate(body.edges())
                   if is_closed_spline(edge) and edge.distance_to(cad.Vertex(start)) <= 1.e-7]
        (index, edge), = choices
        ref = closed_body_conic_reference(body, extrude.id, built.body_names[extrude.id], index,
                                          accepts=is_closed_spline)
        self.assertEqual(ref['version'], 3)
        self.assertTrue(ref['body_frame'])
        payload = {'method': PLANE_CLOSED_SPLINE, 'references': [
            ref, {'kind': 'datum_point', 'feature_id': datum.id}], 'relative': .33}
        section = Feature.create('Native rim section', 'datum_plane', payload)
        replay = built.inserting(len(built.features), [section])
        first = replay.results[section.id]
        self.assertEqual(feature_dependencies(section), {extrude.id, datum.id})
        self.assertLess((first.origin - plane_along_closed_spline(edge, start, 'relative', .33).origin).length, 1.e-8)
        self.assertLess(sketch_edge.distance_to(cad.Vertex(first.origin)), 1.e-7)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Native rim section.fcad')
            save_snapshot(file, replay.latest_solid, [], [], feature_graph=replay)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(restored.feature_step(section.id), section)
        self.assertLess((restored.results[section.id].origin - first.origin).length, 1.e-8)
        prior = restored.to_data()
        with self.assertRaisesRegex(ValueError, 'Referenced geometry could not be matched'):
            restored.edit(extrude.id, parameters={'distance': 11.})
        self.assertEqual(prior, restored.to_data())

    def test_both_ribbon_commands_route_the_native_loop_and_require_a_start(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.plane_along_path_dialog import PlaneAlongClosedSplineDialog, PointAlongClosedSplineDialog
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, datum, sketch, token, _, refs = graph_and_path()
        plotter = pv.Plotter(off_screen=True, window_size=(550, 390))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(plotter)
        manager.timeline_callback = lambda: None
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_sketch_operation_inputs = lambda: ((), ((sketch.id, token),))
        panels, status = [], []
        owner.report_status = status.append
        owner.show_scene_operation = lambda panel, title: panels.append(panel)
        for open_command, panel_type in ((owner.open_point_along_path, PointAlongClosedSplineDialog),
                                         (owner.open_plane_along_path, PlaneAlongClosedSplineDialog)):
            open_command()
            self.assertTrue(panels, status)
            panel = panels.pop()
            self.addCleanup(panel.deleteLater)
            self.addCleanup(panel.reject)
            self.assertIsInstance(panel, panel_type)
            self.assertIsNone(panel.candidate)
            index = next(i for i in range(panel.target.count())
                         if (panel.target.itemData(i) or {}).get('feature_id') == datum.id)
            panel.target.setCurrentIndex(index)
            panel.relative.setValue(.27)
            self.assertIsNotNone(panel.candidate, panel.message.text())
            panel.reverse_loop.setChecked(True)
            selected = panel.candidate.features[-1]
            self.assertTrue(selected.parameters['reverse'])
            self.assertEqual(selected.parameters['references'][0], refs[0])
            self.assertEqual(selected.parameters['references'][1]['feature_id'], datum.id)
            self.assertEqual(len(manager.graph_undo), 0)
            panel.reject()
