"""Conic nearest projection preserves native portions over polygonal openings."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection
from UI.model.sketch_conic_region_closest import (
    PLANAR_CONIC_REGION_ARCHIVE, PLANAR_CONIC_REGION_CLOSEST, nearest_conic_on_polygon_region,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_spline_region_closest import L_SHAPE, OPENING, OUTSIDE, lift_graph, make_link, region


class ConicRegionGeometryTest(unittest.TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_exact_native_circle_on_either_side_of_one_unique_polygonal_rim(self):
        target = region(OUTSIDE, OPENING)
        support = cad.Plane(origin=(5., 1.3, 4.))
        source = cad.Edge.make_circle(2., support, start_angle=35., end_angle=145.)
        result = nearest_conic_on_polygon_region(source, target)
        self.assertEqual(result.topology, ((False, ('CIRCLE', 'LINE', 'CIRCLE')),))
        first, bridge, last = [edge for _, edge in result.edges]
        slope = (3. - 1.3) / 2.
        half_chord = 2. * math.sqrt(1. - slope * slope)
        self.assert_point(bridge.position_at(0.), cad.Vector(5. + half_chord, 3., 0.))
        self.assert_point(bridge.position_at(1.), cad.Vector(5. - half_chord, 3., 0.))
        self.assert_point(first.position_at(1.), bridge.position_at(0.))
        self.assert_point(last.position_at(0.), bridge.position_at(1.))
        self.assertAlmostEqual(first.radius, 2., places=9)
        self.assertAlmostEqual(last.radius, 2., places=9)
        reverse = nearest_conic_on_polygon_region(source.reversed(), target)
        for (_, forward_edge), (_, reverse_edge) in zip(result.edges, reversed(reverse.edges), strict=True):
            self.assert_point(forward_edge.position_at(0.), reverse_edge.position_at(1.))

    def test_tilted_source_circle_projects_native_ellipse_not_rational_surrogate(self):
        target = region(OUTSIDE, OPENING)
        source_plane = cad.Plane(origin=(5., 1.4, 4.), x_dir=(1., 0., 0.), z_dir=(0., -.5, math.sqrt(.75)))
        source = cad.Edge.make_circle(2., source_plane, start_angle=35., end_angle=145.)
        result = nearest_conic_on_polygon_region(source, target)
        self.assertEqual(result.topology, ((False, ('ELLIPSE', 'LINE', 'ELLIPSE')),))
        frame = PolygonRegion.from_face(target)
        native = source.geom_adaptor()
        for t in np.linspace(native.FirstParameter(), native.LastParameter(), 41):
            point = cad.Vector(native.Value(float(t)).Coord())
            expected = frame.point(frame.nearest(frame.coordinates(point)))
            self.assertLess(min(edge.distance_to(cad.Vertex(expected)) for _, edge in result.edges), 2.e-8)
        pose = cad.Pos(12., -7., 8.) * cad.Rot(23., -19., 41.)
        moved = nearest_conic_on_polygon_region(source.moved(pose), target.moved(pose))
        for (_, a), (_, b) in zip(result.edges, moved.edges, strict=True):
            self.assert_point(b.position_at(.37), cad.Vertex(a.position_at(.37)).moved(pose).center())

    def test_closed_ellipse_uses_real_branches_not_four_quadratic_chart_segments(self):
        target = region(L_SHAPE)
        source = cad.Edge.make_ellipse(2.5, 1.35, cad.Plane(origin=(4., 1., 4.)))
        result = nearest_conic_on_polygon_region(source, target)
        self.assertEqual(result.topology, ((True, ('ELLIPSE', 'LINE', 'ELLIPSE')),))
        first, boundary, last = [edge for _, edge in result.edges]
        self.assert_point(first.position_at(0.), last.position_at(1.))
        self.assertAlmostEqual(boundary.center().Y, 0., places=9)
        self.assertGreater(first.length + last.length, 6.)

    def test_edge_on_source_and_nonpolygonal_face_fail_without_reinterpretation(self):
        target = region(OUTSIDE, OPENING)
        edge_on = cad.Plane(origin=(5., 4., 4.), x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))
        source = cad.Edge.make_ellipse(5., 2., edge_on, start_angle=12., end_angle=134.)
        with self.assertRaisesRegex(ValueError, 'projected conic is collapsed'):
            nearest_conic_on_polygon_region(source, target)
        curved = cad.Face(cad.Wire([cad.Edge.make_circle(3.)]))
        native = cad.Edge.make_three_point_arc
        with self.assertRaisesRegex(ValueError, 'finite straight-edged planar region'):
            nearest_conic_on_polygon_region(native((2., 2., 4.), (3., 1., 4.), (5., 2., 4.)), curved)

    def test_bisector_crossing_and_double_root_refuse_distinct_nearest_points(self):
        target = region(L_SHAPE)
        sources = (
            cad.Edge.make_circle(1., cad.Plane(origin=(5., 5., 4.)), start_angle=10., end_angle=80.),
            cad.Edge.make_circle(1., cad.Plane(origin=(5. + math.sqrt(2.), 5., 4.)),
                                 start_angle=103., end_angle=173.),
        )
        for source in sources:
            with self.assertRaisesRegex(ValueError, 'more than one nearest point along the selected conic'):
                nearest_conic_on_polygon_region(source, target)


def conic_graph():
    graph, base, support, source_datum, initial = lift_graph()

    def arc_point(degrees):
        angle = math.radians(degrees)
        return [5. + 2. * math.cos(angle), 1.3 + 2. * math.sin(angle)]

    graph.edit(initial.id, parameters={
        'points': {'s': arc_point(35.), 'e': arc_point(145.), 'm': arc_point(90.)},
        'entities': [{'type': 'arc', 'points': ['s', 'e', 'm']}],
    })
    return graph, base, support, source_datum, graph.feature_step(initial.id)


class ConicProjectionHistoryTest(unittest.TestCase):
    def test_circular_arc_native_branches_track_moved_support_and_archive_version(self):
        graph, base, support, source_datum, source = conic_graph()
        link, geometry = make_link(graph, source, support)
        self.assertEqual(link['direction_mode'], PLANAR_CONIC_REGION_CLOSEST)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE', 'LINE', 'CIRCLE']}])
        self.assertEqual(len(geometry.edges), 3)
        receiver = Feature.create('Receiving projected conic', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, source_datum.id)
        built = graph.inserting(len(graph.features), [receiver])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Conic region nearest.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.edit(base.id, parameters={'origin': [0., 0., -2.]})
            live = loaded.results[receiver.id].linked_edges
            self.assertEqual([edge.geom_type.name for _, edge in live], ['CIRCLE', 'LINE', 'CIRCLE'])
            self.assertTrue(all(abs(edge.center().Z + 2.) < 1.e-7 for _, edge in live))
            loaded.edit(source_datum.id, parameters={'origin': [0., -1., 4.]})
            with self.assertRaises(SurfaceProjectionReferenceLost):
                rebuild_surface_projection(link, loaded.results[source.id], loaded.results[support.id], None)
            lost, = lost_projections(loaded, receiver.id)
            self.assertEqual(lost.identifier, link['id'])
            self.assertTrue(lost.can_relink)
            with ZipFile(file) as previous:
                records = {name: previous.read(name) for name in previous.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], PLANAR_CONIC_REGION_ARCHIVE)
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, data in records.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(file)

    def test_relink_requires_original_conic_group_despite_new_valid_nearest_shape(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, support, source_datum, source = conic_graph()
        link, _ = make_link(graph, source, support)
        receiver = Feature.create('Receiving projected conic', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, source_datum.id)
        saved = graph.inserting(len(graph.features), [receiver])
        saved.edit(source_datum.id, parameters={'origin': [0., -1., 4.]})
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph, manager.history_edit_id = saved, receiver.id
        session = SketchSurfaceProjectionSession(manager, source.id, support.id, lambda: ('closest', None),
                                                 repair_id=link['id'])
        self.addCleanup(session.close)
        session.source = next(iter(session.lines))
        current, geometry = make_link(saved, source, support, preserve_conic_region=True, link_id=link['id'])
        self.assertEqual(current['direction_mode'], PLANAR_CONIC_REGION_CLOSEST)
        self.assertEqual(len(geometry.edges), 1)
        with self.assertRaisesRegex(ValueError, 'original nearest conic curve types'):
            session._build_link(0, saved, 'closest', None)
