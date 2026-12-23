"""Finite nearest links retain an exact native circular rim in polygon stock."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets
import pyvista as pv

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.sketch_spline_pierced_region import (
    PLANAR_SPLINE_PIERCED_ARCHIVE, PLANAR_SPLINE_PIERCED_CLOSEST, nearest_spline_on_pierced_polygon,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_spline_region_closest import make_link, source_cv


def support_face(*, center=(5., 5.), radius=2., extra=()):
    outer = cad.Wire.make_polygon(((0., 0., 0.), (12., 0., 0.), (12., 10., 0.), (0., 10., 0.)), close=True)
    circle = cad.Wire.make_circle(radius, plane=cad.Plane(origin=(*center, 0.)))
    return cad.Face(outer, [circle, *extra])


def model():
    base = Feature.create('Original face datum', 'datum_plane', {})
    profile = Feature.create('Stock with circular opening', 'planar_sketch', {
        'points': {'p': [0., 0.], 'q': [12., 0.], 'r': [12., 10.], 's': [0., 10.], 'o': [5., 5.]},
        'entities': [{'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']},
                     {'type': 'circle', 'center': 'o', 'radius': 'boreRadius'}],
    }, base.id)
    parent = FeatureGraph([base, profile], {'boreRadius': '2 mm'})
    sketch = parent.results[profile.id]
    key, = [name for name, face in zip(sketch.profile_keys, sketch.profiles, strict=True) if face.inner_wires()]
    patch = Feature.create('Independent pierced surface', PATCH_KIND, {'profile_key': key}, profile.id)
    upper = Feature.create('Curve source support', 'datum_plane', {'origin': [0., 0., 4.]})
    source = Feature.create('Native off-center spline', 'planar_sketch', {
        'points': {'a': [2., 3.8], 'b': [5., 4.2], 'c': [8., 3.8]},
        'entities': [{'type': 'nurbs', 'points': ['a', 'b', 'c'], 'degree': 2,
                      'knots': [0., 0., 0., 1., 1., 1.], 'weights': [1., 1.2, 1.]}],
    }, upper.id)
    return parent.inserting(2, [patch, upper, source]), base, patch, upper, source


class PiercedSplineGeometryTest(unittest.TestCase):
    def test_exact_rim_and_weighted_pieces_on_an_off_center_projection(self):
        target = support_face()
        source = source_cv(((2., 3.8), (5., 4.2), (8., 3.8)), (1., 1.2, 1.))
        group = nearest_spline_on_pierced_polygon(source, target)
        self.assertEqual(group.topology, ((False, ('BEZIER', 'CIRCLE', 'BEZIER')),))
        first, arc, last = (edge for _, edge in group.edges)
        circle = BRepAdaptor_Curve(arc.wrapped).Circle()
        self.assertAlmostEqual(circle.Radius(), 2.)
        np.testing.assert_allclose(circle.Location().Coord(), (5., 5., 0.), atol=1.e-9)
        self.assertLess((first.position_at(1.) - arc.position_at(0.)).length, 2.e-8)
        self.assertLess((arc.position_at(1.) - last.position_at(0.)).length, 2.e-8)
        native = source.geom_adaptor()
        for t in np.linspace(0., 1., 31):
            value = native.Value(float(t))
            radial = cad.Vector(value.X() - 5., value.Y() - 5., 0.)
            foot = cad.Vector(5., 5., 0.) + (radial.normalized() * 2. if radial.length < 2. else radial)
            self.assertLess(min(edge.distance_to(cad.Vertex(foot)) for _, edge in group.edges), 3.e-8)
        back = nearest_spline_on_pierced_polygon(source.reversed(), target)
        first_back = back.edges[0][1]
        self.assertLess((first_back.position_at(0.) - last.position_at(1.)).length, 2.e-8)

    def test_radial_center_and_even_multiplicity_contact_cannot_be_joined(self):
        target = support_face()
        for points in (((2., 5.), (5., 5.), (8., 5.)), ((4.5, 6.), (5.5, 4.), (4.5, 6.))):
            with self.subTest(points=points), self.assertRaisesRegex(ValueError, 'center is not unique'):
                nearest_spline_on_pierced_polygon(source_cv(points, (1., 1., 1.)), target)

    def test_multiple_holes_do_not_compete_across_material_and_world_pose_is_preserved(self):
        hole = cad.Wire.make_circle(1.3, plane=cad.Plane(origin=(9., 5., 0.)))
        target = support_face(center=(3., 5.), radius=1.5, extra=(hole,))
        source = source_cv(((1., 4.2), (6., 4.1), (11., 4.2)), (1., .9, 1.))
        result = nearest_spline_on_pierced_polygon(source, target)
        self.assertEqual(result.topology, ((False, ('BEZIER', 'CIRCLE', 'BEZIER', 'CIRCLE', 'BEZIER')),))
        pose = cad.Pos(5., 6., -2.) * cad.Rot(23., -12., 18.)
        moved = nearest_spline_on_pierced_polygon(source.moved(pose), target.moved(pose))
        for (_, a), (_, b) in zip(result.edges, moved.edges, strict=True):
            for t in (0., .3, 1.):
                self.assertLess((cad.Vertex(a.position_at(t)).moved(pose).center() - b.position_at(t)).length, 3.e-8)


    def test_one_exact_rim_carries_a_closed_multispan_spline_across_its_seam(self):
        support = support_face()
        points = [cad.Vector(5. + .8 * np.cos(t), 5. + .6 * np.sin(t), 4.)
                  for t in np.linspace(0., 2. * np.pi, 10, endpoint=False)]
        source = cad.Edge.make_spline(points, periodic=True)
        for directed in (source, source.reversed()):
            result = nearest_spline_on_pierced_polygon(directed, support)
            self.assertEqual(result.topology, ((True, ('CIRCLE',)),))
            edge = result.edges[0][1]
            self.assertTrue(edge.is_closed)
            self.assertAlmostEqual(edge.length, 4. * np.pi, places=8)
            start = directed.position_at(0.) - cad.Vector(5., 5., 4.)
            expected = cad.Vector(5., 5., 0.) + 2. * start.normalized()
            self.assertLess((edge.position_at(0.) - expected).length, 2.e-8)
            self.assertGreater(edge.tangent_at(0.).dot(directed.tangent_at(0.)), .99)

    def test_contiguous_open_multispan_rim_run_has_no_parameter_knot_edges(self):
        support = support_face()
        points = [cad.Vector(5. + .8 * np.cos(t), 5. + .55 * np.sin(t), 4.)
                  for t in np.linspace(.15, 2.5, 6)]
        source = cad.Edge.make_spline(points)
        result = nearest_spline_on_pierced_polygon(source, support)
        self.assertEqual(result.topology, ((False, ('CIRCLE',)),))
        edge = result.edges[0][1]
        for station in (0., .1, .3, .7, .9, 1.):
            p = source.position_at(station)
            radial = cad.Vector(p.X - 5., p.Y - 5., 0.)
            foot = cad.Vector(5., 5., 0.) + radial.normalized() * 2.
            self.assertLess(edge.distance_to(cad.Vertex(foot)), 2.e-8)


class PiercedSplineHistoryTest(unittest.TestCase):
    def test_recipe_uses_v557_and_loses_the_link_if_rim_no_longer_exists(self):
        graph, base, patch, upper, source = model()
        link, geometry = make_link(graph, source, patch)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_PIERCED_CLOSEST)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['BEZIER', 'CIRCLE', 'BEZIER']}])
        self.assertEqual(len(geometry.edges), 3)
        receiver = Feature.create('Linked nearest path', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, upper.id)
        built = graph.inserting(len(graph.features), [receiver])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Exact nearest rim spline.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as previous:
                records = {name: previous.read(name) for name in previous.namelist()}
            meta = json.loads(records['manifest.json'])
            self.assertEqual(meta['version'], PLANAR_SPLINE_PIERCED_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.edit(base.id, parameters={'origin': [0., 0., -3.]})
            names = tuple(name for name, _ in built.results[receiver.id].linked_edges)
            self.assertEqual(tuple(name for name, _ in loaded.results[receiver.id].linked_edges), names)
            self.assertTrue(all(abs(edge.center().Z + 3.) < 1.e-7 for _, edge in loaded.results[receiver.id].linked_edges))
            loaded.set_parameters({'boreRadius': '.4 mm'})
            with self.assertRaises(SurfaceProjectionReferenceLost):
                rebuild_surface_projection(link, loaded.results[source.id], loaded.results[patch.id], None)
            self.assertEqual(set(loaded.results[receiver.id].unresolved_section_curves), set(names))
            meta['version'] -= 1
            records['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, data in records.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(file)

    def test_preview_draws_native_rim_and_strict_relink_keeps_pierced_mode(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, patch, upper, source = model()
        link, geometry = make_link(graph, source, patch, preserve_spline_pierced=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_PIERCED_CLOSEST)
        self.assertEqual(geometry.edges[1][1].geom_type, cad.GeomType.CIRCLE)
        receiver = Feature.create('Receiving sketch', 'planar_sketch', {'points': {}, 'entities': []}, upper.id)
        graph = graph.inserting(len(graph.features), [receiver])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph, manager.history_edit_id = graph, receiver.id
        session = SketchSurfaceProjectionSession(manager, source.id, patch.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        session.source = next(iter(session.lines))
        session.face = 0
        session._preview_faces((0,))
        self.assertIsNotNone(session.preview_link)
        self.assertEqual(session.preview_link['direction_mode'], PLANAR_SPLINE_PIERCED_CLOSEST)
        self.assertEqual(len(session.preview), 3)
        new, projected = make_link(graph, source, patch, preserve_spline_pierced=True,
                                   link_id=session.preview_link['id'])
        self.assertEqual(new, session.preview_link)
        self.assertEqual(projected.edges[1][1].geom_type, cad.GeomType.CIRCLE)
