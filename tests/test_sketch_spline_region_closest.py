"""Finite nearest projection of native rational splines to concave planar regions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from scipy.optimize import brentq

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
    rebuild_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.sketch_spline_region_closest import (
    PLANAR_SPLINE_REGION_ARCHIVE, PLANAR_SPLINE_REGION_CLOSEST, nearest_spline_on_polygon_region,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND


L_SHAPE = ((0., 0.), (8., 0.), (8., 3.), (3., 3.), (3., 8.), (0., 8.))
OUTSIDE = ((0., 0.), (10., 0.), (10., 10.), (0., 10.))
OPENING = ((3., 3.), (3., 7.), (7., 7.), (7., 3.))


def region(outer, hole=()):
    def wire(points):
        return cad.Wire.make_polygon([(*point, 0.) for point in points], close=True)

    return cad.Face(wire(outer), [wire(hole)] if hole else [])


def source_cv(coords, weights):
    return cad.Edge.make_bezier(*[(*point, 4.) for point in coords], weights=weights)


def lift_graph():
    base = Feature.create('Support datum', 'datum_plane', {})
    scalars = {f'p{i}': list(point) for i, point in enumerate(OUTSIDE)}
    scalars.update({f'h{i}': list(point) for i, point in enumerate(OPENING)})
    shell = Feature.create('Polygonal opening', 'planar_sketch', {
        'points': scalars,
        'entities': [{'type': 'line', 'points': ['p0', 'p1', 'p2', 'p3', 'p0']},
                     {'type': 'line', 'points': ['h0', 'h1', 'h2', 'h3', 'h0']}],
    }, base.id)
    graph = FeatureGraph([base, shell], {'height': '4.8 mm'})
    support = Feature.create('Independent holed face', PATCH_KIND,
                             {'profile_key': graph.results[shell.id].profile_keys[0]}, shell.id)
    source_datum = Feature.create('Projection source datum', 'datum_plane', {'origin': [0., 0., 4.]})
    source = Feature.create('Rational crossing', 'planar_sketch', {
        'points': {'s': [2., 1.8], 'm': [5., 'height'], 't': [8., 1.8]},
        'entities': [{'type': 'nurbs', 'points': ['s', 'm', 't'], 'degree': 2,
                      'knots': [0., 0., 0., 1., 1., 1.], 'weights': [1., 1.1, 1.]}],
    }, source_datum.id)
    return graph.inserting(len(graph.features), [support, source_datum, source]), base, support, source_datum, source


def make_link(graph, source, support, **kwargs):
    sketch = graph.results[source.id]
    (key, _), = named_surface_projection_curves(sketch)
    shape = graph.results[support.id]
    return make_surface_projection(source.id, sketch, key, support.id, shape,
                                   0, graph.body_names.get(support.id), closest=True, **kwargs)


class RegionSplineGeometryTest(unittest.TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_exact_rational_subcurve_and_monotone_boundary_on_concave_face(self):
        target = region(L_SHAPE)
        source = source_cv(((2., 1.), (4., 1.), (6., -2.)), (1., .75, 1.4))
        arc, boundary = [edge for _, edge in nearest_spline_on_polygon_region(source, target).edges]
        self.assertEqual(arc.geom_type, cad.GeomType.BEZIER)
        self.assertEqual(boundary.geom_type, cad.GeomType.LINE)
        evaluator = source.geom_adaptor()
        station = brentq(lambda t: evaluator.Value(t).Y(), 0., 1.)
        crossing = evaluator.Value(station)
        self.assert_point(arc.position_at(1.), cad.Vector(crossing.X(), 0., 0.))
        self.assert_point(boundary.position_at(0.), arc.position_at(1.))
        self.assert_point(boundary.position_at(1.), cad.Vector(6., 0., 0.))
        for t in (0., .1, .2, .4):
            q = evaluator.Value(station * t)
            self.assertLess(arc.distance_to(cad.Vertex(q.X(), q.Y(), 0.)), 2.e-8)
        reverse = nearest_spline_on_polygon_region(source.reversed(), target)
        self.assertEqual([edge.geom_type for _, edge in reverse.edges], [cad.GeomType.LINE, cad.GeomType.BEZIER])
        self.assert_point(reverse.edges[0][1].position_at(0.), boundary.position_at(1.))

    def test_crosses_polygonal_hole_only_on_one_unique_nearest_rim(self):
        target = region(OUTSIDE, OPENING)
        source = source_cv(((2., 1.8), (5., 4.8), (8., 1.8)), (1., 1.1, 1.))
        result = nearest_spline_on_polygon_region(source, target)
        self.assertEqual(result.topology, ((False, ('BEZIER', 'LINE', 'BEZIER')),))
        first, bridge, last = [edge for _, edge in result.edges]
        self.assert_point(first.position_at(1.), bridge.position_at(0.))
        self.assert_point(bridge.position_at(1.), last.position_at(0.))
        self.assertAlmostEqual(bridge.center().Y, 3.)
        self.assertTrue(3. < bridge.position_at(0.).X < bridge.position_at(1.).X < 7.)
        self.assertAlmostEqual(bridge.center().Z, 0.)
        frame = PolygonRegion.from_face(target)
        native = source.geom_adaptor()
        for t in np.linspace(0., 1., 51):
            p = cad.Vector(native.Value(float(t)).Coord())
            point = frame.point(frame.nearest(frame.coordinates(p)))
            self.assertLess(min(edge.distance_to(cad.Vertex(point)) for _, edge in result.edges), 2.e-8)

    def test_unequal_nearest_feet_at_crossing_even_root_and_constant_tie_refuse(self):
        target = region(L_SHAPE)
        cases = (
            ((4., 6.), (5., 5.), (6., 4.)),  # crossing the two active boundaries
            ((5.4, 5.), (4.6, 5.), (5.4, 5.)),  # equality only at a repeated root
            ((4., 4.), (5., 5.), (6., 6.)),  # distinct feet tied for all t
        )
        for points in cases:
            with self.subTest(points=points), self.assertRaisesRegex(ValueError, 'more than one nearest point'):
                nearest_spline_on_polygon_region(source_cv(points, (1., 1., 1.)), target)

    def test_closed_native_spline_remains_one_closed_boundary_chain(self):
        target = region(L_SHAPE)
        points = ((1.5, 1.3), (2.8, .65), (4.5, -.35), (6., -.2), (6.9, .8),
                  (6., 2.1), (3.8, 2.2), (2.1, 2.))
        source = cad.Edge.make_spline([(*p, 4.) for p in points], periodic=True)
        result = nearest_spline_on_polygon_region(source, target)
        (closed, native_types), = result.topology
        self.assertTrue(closed)
        self.assertIn('LINE', native_types)
        self.assertIn('BEZIER', native_types)
        first, last = result.edges[0][1], result.edges[-1][1]
        self.assert_point(first.position_at(0.), last.position_at(1.))
        self.assertTrue(all(target.distance_to(cad.Vertex(edge.position_at(.43))) < 1.e-7 for _, edge in result.edges))

    def test_target_pose_does_not_change_directed_rational_geometry(self):
        face = region(OUTSIDE, OPENING)
        source = source_cv(((2., 1.8), (5., 4.8), (8., 1.8)), (1., 1.1, 1.))
        local = nearest_spline_on_polygon_region(source, face)
        pose = cad.Pos(11., -7., 23.) * cad.Rot(19., 34., -21.)
        transformed = nearest_spline_on_polygon_region(source.moved(pose), face.moved(pose))
        self.assertEqual(local.topology, transformed.topology)
        for (_, a), (_, b) in zip(local.edges, transformed.edges, strict=True):
            for t in (0., .5, 1.):
                expected = cad.Vertex(a.position_at(t)).moved(pose).center()
                self.assert_point(b.position_at(t), expected)


class RegionSplineProjectionHistoryTest(unittest.TestCase):
    def test_spline_region_recipe_rebuilds_roundtrips_and_fails_closed_at_new_topology(self):
        graph, base, support, source_datum, source = lift_graph()
        link, geometry = make_link(graph, source, support)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_REGION_CLOSEST)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['BEZIER', 'LINE', 'BEZIER']}])
        self.assertEqual(len(geometry.edges), 3)
        dest = Feature.create('Linked path on hole', 'planar_sketch', {'points': {}, 'entities': [], 'links': [link]},
                              source_datum.id)
        built = graph.inserting(len(graph.features), [dest])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Polygon spline nearest.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.edit(base.id, parameters={'origin': [0., 0., -3.]})
            names = tuple(name for name, _ in built.results[dest.id].linked_edges)
            self.assertEqual(tuple(name for name, _ in loaded.results[dest.id].linked_edges), names)
            self.assertTrue(all(abs(edge.center().Z + 3.) < 1.e-7 for _, edge in loaded.results[dest.id].linked_edges))
            previous_edges = loaded.results[dest.id].linked_edges
            loaded.set_parameters({'height': '3 mm'})
            with self.assertRaises(SurfaceProjectionReferenceLost):
                rebuild_surface_projection(link, loaded.results[source.id], loaded.results[support.id], None)
            result = loaded.results[dest.id]
            self.assertEqual(set(result.unresolved_section_curves), set(names))
            (lost,) = lost_projections(loaded, dest.id)
            self.assertEqual(lost.identifier, link['id'])
            self.assertTrue(lost.can_relink)
            for (name, old), (new, retained) in zip(previous_edges, result.linked_edges, strict=True):
                self.assertEqual(name, new)
                self.assertLess((old.position_at(.5) - retained.position_at(.5)).length, 2.e-8)
            with ZipFile(file) as previous:
                records = {name: previous.read(name) for name in previous.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], PLANAR_SPLINE_REGION_ARCHIVE)
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, data in records.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(file)

    def test_canvas_closest_candidate_reviews_native_pieces_and_keeps_relink_mode(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, support, source_datum, source = lift_graph()
        dest = Feature.create('Receiving sketch', 'planar_sketch', {'points': {}, 'entities': []}, source_datum.id)
        graph = graph.inserting(len(graph.features), [dest])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph, manager.history_edit_id = graph, dest.id
        session = SketchSurfaceProjectionSession(manager, source.id, support.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        session.source = next(iter(session.lines))
        session.face = 0
        session._preview_faces((0,))
        self.assertIsNotNone(session.preview_link)
        self.assertEqual(session.preview_link['direction_mode'], PLANAR_SPLINE_REGION_CLOSEST)
        self.assertEqual(len(session.preview), 3)
        new, projected = make_link(graph, source, support, preserve_spline_region=True,
                                   link_id=session.preview_link['id'])
        self.assertEqual(new, session.preview_link)
        self.assertEqual(len(projected.edges), 3)

        saved = Feature.create('Receiving closed-review sketch', 'planar_sketch',
                               {'points': {}, 'entities': [], 'links': [session.preview_link]}, source_datum.id)
        committed = graph.inserting(len(graph.features), [saved])
        committed.set_parameters({'height': '3 mm'})
        manager.history_edit_graph, manager.history_edit_id = committed, saved.id
        repair = SketchSurfaceProjectionSession(manager, source.id, support.id, lambda: ('closest', None),
                                                repair_id=new['id'])
        self.addCleanup(repair.close)
        repair.source = next(iter(repair.lines))
        with self.assertRaisesRegex(ValueError, 'original nearest spline curve types'):
            repair._build_link(0, committed, 'closest', None)
