"""Reviewed solid cycles stay pinned to real body topology."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.closed_fit_path import MeasuredFitLoop, plane_along_closed_fit, point_along_closed_fit
from UI.model.closed_solid_path import (
    CLOSED_SOLID_CHAIN_ARCHIVE, PLANE_CLOSED_SOLID, POINT_CLOSED_SOLID,
    closed_solid_chain_reference, resolve_closed_solid_path,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from test_closed_mixed_path import rounded_chain


def native_solid_loop(*, spline=False):
    graph, datum, sketch, _ = rounded_chain(spline=spline)
    stock = Feature.create('Extruded native rim', 'extrude', {'distance': 5.}, sketch.id)
    graph = graph.inserting(len(graph.features), [stock])
    frame = graph.results[datum.id]
    shape = graph.latest_solid
    indices = [i for i, edge in enumerate(shape.edges())
               if all(abs((edge.position_at(t) - frame.origin).dot(frame.z_dir) - 5.) < 1.e-7
                      for t in (0., .5, 1.))]
    return graph, datum, stock, indices


def shape_edge_index(shape, a, b):
    requested = [cad.Vector(*point) for point in (a, b)]
    found = [i for i, edge in enumerate(shape.edges()) if len(edge.vertices()) == 2 and
             all(any((vertex.center() - p).length < 1.e-7 for vertex in edge.vertices()) for p in requested)]
    i, = found
    return i


class ClosedSolidPathGeometryTest(unittest.TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_native_rim_is_same_solid_same_edges_and_exact_length(self):
        graph, datum, stock, indices = native_solid_loop()
        shape, names = graph.latest_solid, graph.body_names[stock.id]
        ref = closed_solid_chain_reference(shape, stock.id, names, indices)
        self.assertEqual(ref, closed_solid_chain_reference(shape, stock.id, names, indices[::-1]))
        self.assertIsNone(closed_solid_chain_reference(shape, stock.id, names, indices[:-1]))
        self.assertEqual(len(indices), 4)
        self.assertTrue(all(item['version'] == 3 and item['body_id'] == ref['body_id']
                            and item['body_frame'] is True for item in ref['edges']))
        path = resolve_closed_solid_path(ref, graph.results, graph.body_names, plane=True)
        measured = MeasuredFitLoop.make(path, plane=True)
        self.assertAlmostEqual(measured.length, 16. + 4. * math.pi, places=8)
        self.assertTrue(all(any(edge.is_same(source) for source in shape.edges()) for edge in path.edges))
        origin = path.edges[0].position_at(0.)
        terminal = path.edges[1].position_at(.3)
        travel = measured.segments[0].length + .3 * measured.segments[1].length
        self.assert_point(point_along_closed_fit(path, origin, 'distance', travel), terminal)
        self.assert_point(point_along_closed_fit(path, terminal, 'distance', travel, reverse=True), origin)
        plane = plane_along_closed_fit(path, origin, 'distance', travel, roll=90.)
        self.assert_point(plane.origin, terminal)
        self.assertAlmostEqual(plane.x_dir.dot(graph.results[datum.id].z_dir), 0., places=9)

    def test_body_local_review_follows_a_rigid_pose_without_world_coordinate_matching(self):
        graph, _, stock, indices = native_solid_loop(spline=True)
        shape = graph.latest_solid
        ref = closed_solid_chain_reference(shape, stock.id, graph.body_names[stock.id], indices)
        baseline = resolve_closed_solid_path(ref, graph.results, graph.body_names, plane=True)
        start = baseline.edges[1].position_at(.37)
        original = plane_along_closed_fit(baseline, start, 'relative', .29, roll=-31.)
        pose = cad.Pos(13., -7., 4.) * cad.Rot(-23., 39., 11.)
        moved = resolve_closed_solid_path(ref, {stock.id: shape.moved(pose)}, graph.body_names, plane=True)

        def transform(point):
            return cad.Vertex(point).moved(pose).center()

        plane = plane_along_closed_fit(moved, transform(start), 'relative', .29, roll=-31.)
        self.assert_point(plane.origin, transform(original.origin))
        self.assert_point(plane.x_dir, transform(original.origin + original.x_dir) - plane.origin)
        self.assert_point(plane.z_dir, transform(original.origin + original.z_dir) - plane.origin)

    def test_native_nonplanar_wire_remains_a_point_path_but_not_one_plane(self):
        box = cad.Box(4., 5., 6., align=(cad.Align.MIN, cad.Align.MIN, cad.Align.MIN))
        route = ((0, 0, 0), (4, 0, 0), (4, 5, 0), (4, 5, 6), (0, 5, 6), (0, 0, 6))
        indices = [shape_edge_index(box, a, b) for a, b in zip(route, (*route[1:], route[0]), strict=True)]
        names = ('box-1',)
        ref = closed_solid_chain_reference(box, 'source', names, indices)
        path = resolve_closed_solid_path(ref, {'source': box}, {'source': names})
        self.assertAlmostEqual(MeasuredFitLoop.make(path, plane=False).length, 30.)
        near = path.edges[0].position_at(0.)
        far = path.edges[1].position_at(1.)
        distance = path.edges[0].length + path.edges[1].length
        self.assert_point(point_along_closed_fit(path, near, 'distance', distance), far)
        with self.assertRaisesRegex(ValueError, 'lying in one plane'):
            resolve_closed_solid_path(ref, {'source': box}, {'source': names}, plane=True)

    def test_closed_rims_of_two_bodies_cannot_masquerade_as_one_reviewed_cycle(self):
        a = cad.Box(4., 5., 6., align=(cad.Align.MIN, cad.Align.MIN, cad.Align.MIN))
        b = a.moved(cad.Pos(4., 5., 0.))
        shape = cad.Compound([a, b])
        # Each component has its own persistent topological rim even when
        # only a single top corner of the two rims occupies the same XYZ.
        upper = [i for i, edge in enumerate(shape.edges())
                 if all(abs(edge.position_at(t).Z - 6.) < 1.e-9 for t in (0., .5, 1.))]
        self.assertEqual(len(upper), 8)
        with self.assertRaisesRegex(ValueError, 'single named solid'):
            closed_solid_chain_reference(shape, 'source', ('a', 'b'), upper)

    def test_tampered_saved_flags_and_repeated_edges_do_not_reorder_the_loop(self):
        graph, _, stock, indices = native_solid_loop(spline=True)
        ref = closed_solid_chain_reference(graph.latest_solid, stock.id, graph.body_names[stock.id], indices)
        path = resolve_closed_solid_path(ref, graph.results, graph.body_names, plane=True)
        spline, = [e for e in path.edges if e.geom_type == cad.GeomType.BSPLINE]
        expected = spline.position_at(.2)
        self.assert_point(plane_along_closed_fit(path, expected, 'relative', 1.).origin, expected)
        swapped = [ref['edges'][0], ref['edges'][2], ref['edges'][1], ref['edges'][3]]
        flipped = [*ref['reversed'][:1], not ref['reversed'][1], *ref['reversed'][2:]]
        for damaged in ({**ref, 'edges': swapped}, {**ref, 'reversed': flipped},
                        {**ref, 'edges': [ref['edges'][0]] * len(indices)}):
            with self.assertRaisesRegex(ValueError, 'order, or orientation'):
                resolve_closed_solid_path(damaged, graph.results, graph.body_names)


class ClosedSolidPathHistoryTest(unittest.TestCase):
    def test_exact_v554_roundtrip_with_body_local_refs_and_live_distance(self):
        graph, _, stock, indices = native_solid_loop()
        shape = graph.latest_solid
        ref = closed_solid_chain_reference(shape, stock.id, graph.body_names[stock.id], indices)
        loop = resolve_closed_solid_path(ref, graph.results, graph.body_names)
        start = loop.edges[0].position_at(0.)
        mark = Feature.create('Reviewed rim start', 'datum_point', {'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': list(start)},
        ]})
        point = Feature.create('Station', 'datum_point', {'method': POINT_CLOSED_SOLID, 'references': [
            ref, {'kind': 'datum_point', 'feature_id': mark.id}], 'distance': 'travel'})
        plane = Feature.create('Stock section', 'datum_plane', {'method': PLANE_CLOSED_SOLID, 'references': [
            ref, {'kind': 'datum_point', 'feature_id': mark.id}], 'distance': 'travel', 'roll': '24 deg'})
        built = graph.inserting(len(graph.features), [mark, point, plane])
        self.assertEqual(feature_dependencies(plane), {stock.id, mark.id})
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Solid loop.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.set_parameters({**loaded.parameters, 'travel': '2.5 mm'})
            moved = loaded.results[point.id]
            self.assertLess((moved - loaded.results[plane.id].origin).length, 2.e-8)
            self.assertGreater((moved - built.results[point.id]).length, 1.)
            self.assertEqual(loaded.feature_step(plane.id).parameters['references'][0], ref)
            with ZipFile(file) as old:
                records = {name: old.read(name) for name in old.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], CLOSED_SOLID_CHAIN_ARCHIVE)
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, content in records.items():
                    archive.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'closed solid chain construction archive'):
                load_snapshot(file)

    def test_canvas_routes_selected_closed_solid_edges_and_retains_open_solid_path(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.plane_along_path_dialog import PointAlongClosedSolidDialog, PointAlongPathDialog
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, stock, indices = native_solid_loop()
        ref = closed_solid_chain_reference(graph.latest_solid, stock.id, graph.body_names[stock.id], indices)
        path = resolve_closed_solid_path(ref, graph.results, graph.body_names)
        mark = Feature.create('Rim start', 'datum_point', {'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': list(path.edges[0].position_at(.32))},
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
        for selection, expected in ((indices, PointAlongClosedSolidDialog), (indices[:-1], PointAlongPathDialog)):
            manager.selected_edge_indices = set(selection)
            owner.open_point_along_path()
            self.assertTrue(panels, status)
            panel = panels.pop()
            self.addCleanup(panel.deleteLater)
            self.addCleanup(panel.reject)
            self.assertIs(type(panel), expected)
            if expected is PointAlongClosedSolidDialog:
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
