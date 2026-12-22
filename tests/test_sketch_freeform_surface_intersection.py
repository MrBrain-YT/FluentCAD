"""Finite intersections of actual Bézier/B-spline model faces."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.GeomConvert import GeomConvert

from UI.model.bezier_surface import BEZIER_SURFACE_KIND, bezier_surface
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (make_face_pair_intersection, make_surface_projection,
                                         named_surface_projection_curves)
from UI.model.sketch_surface_intersections import (intersect_sketch_curtain, intersect_sketch_curtain_pieces,
                                                   intersect_trimmed_faces)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_independent_surface_projection import rectangle_panel, source_line, dest_sketch


def quadratic_patch(height=4.):
    return {'origin': [0., 0., 0.], 'span': [10., 10.], 'heights': [0., 0., height / 3., height] * 4}


class FreeformSketchSectionTest(unittest.TestCase):
    def assert_quadratic_curve(self, edge, face, height=4., y=5.):
        self.assertIn(edge.geom_type, (cad.GeomType.BEZIER, cad.GeomType.BSPLINE, cad.GeomType.PARABOLA))
        self.assertTrue(edge.is_valid)
        self.assertLessEqual(BRep_Tool.Tolerance_s(edge.wrapped), 5.1e-6)
        for t in (0., .04, .13, .29, .41, .5, .61, .8, .94, 1.):
            p = edge.position_at(t)
            self.assertAlmostEqual(p.Y, y, places=6)
            self.assertAlmostEqual(p.Z, height * (p.X / 10.)**2, places=6)
            self.assertLess(face.distance_to(cad.Vertex(*p)), 2.e-6)

    def test_native_bezier_and_bspline_cross_sections_match_the_height_field(self):
        target = bezier_surface(quadratic_patch()).face
        curve = cad.Edge.make_line((-2., 5., 10.), (12., 5., 10.))
        spline = GeomConvert.SurfaceToBSplineSurface_s(BRepAdaptor_Surface(target.wrapped).Bezier())
        builder = BRepBuilderAPI_MakeFace(spline, 0., 1., 0., 1., 1.e-7)
        self.assertTrue(builder.IsDone())
        bspline = cad.Face(builder.Face())
        self.assertEqual(bspline.geom_type, cad.GeomType.BSPLINE)
        for face in (target, bspline):
            with self.subTest(kind=face.geom_type):
                result = intersect_sketch_curtain(curve, (0., 0., 1.), face)
                self.assert_quadratic_curve(result, face)
                self.assertAlmostEqual(result.position_at(0.).X, 0.)
                self.assertAlmostEqual(result.position_at(1.).X, 10.)
                (grouped,) = intersect_sketch_curtain_pieces(curve.reversed(), (0., 0., 1.), face)
                self.assertAlmostEqual(grouped.position_at(0.).X, 10.)
                self.assertAlmostEqual(grouped.position_at(1.).X, 0.)
                self.assert_quadratic_curve(grouped, face)

    def test_trimmed_face_pair_honors_both_finite_supports_and_excludes_tangency(self):
        target = bezier_surface(quadratic_patch()).face
        plane = cad.Face.make_rect(6., 12., cad.Plane(origin=(5., 5., 4.),
                                                          x_dir=(1., 0., 0.), z_dir=(0., 1., 0.)))
        (curve,) = intersect_trimmed_faces(plane, target)
        self.assert_quadratic_curve(curve, target)
        self.assertEqual({round(curve.position_at(t).X, 7) for t in (0., 1.)}, {2., 8.})
        disjoint = plane.moved(cad.Pos(0., 30., 0.))
        with self.assertRaises(ValueError):
            intersect_trimmed_faces(disjoint, target)
        tangent = cad.Face.make_rect(12., 12., cad.Plane(origin=(0., 5., 0.)))
        with self.assertRaises(ValueError):
            intersect_trimmed_faces(tangent, target)

    def test_freeform_section_graph_reopens_recalculates_and_versions_both_recipes(self):
        surface = Feature.create('Quadratic freeform', BEZIER_SURFACE_KIND, quadratic_patch())
        graph, plane, line = source_line(FeatureGraph([surface]), start=(-2., 5.), end=(12., 5.),
                                          center=(0., 0., 10.))
        graph, _, crossing = rectangle_panel(graph, 'Cutting panel', center=(5., 5., 4.),
                                             normal=(0., 1., 0.), width=6., height=12.)
        sketch = graph.results[line.id]
        (key, _), = named_surface_projection_curves(sketch)
        link1, _ = make_surface_projection(line.id, sketch, key, surface.id, graph.results[surface.id], 0,
                                            None, intersection=True, all_pieces=True)
        self.assertEqual(link1['direction_mode'], 'curtain_bezier_group')
        link2, _ = make_face_pair_intersection(crossing.id, graph.results[crossing.id], None, 0,
                                               surface.id, graph.results[surface.id], None, 0)
        graph, first = dest_sketch(graph, plane, link1)
        graph, second = dest_sketch(graph, plane, link2)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'freeform.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 322)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.edit(surface.id, parameters=quadratic_patch(6.))
        for destination, length_limit in ((first, 10.), (second, 6.)):
            ((identity, curve),) = loaded.results[destination.id].linked_edges
            self.assertTrue(identity.startswith((link1 if destination == first else link2)['id']))
            self.assertGreater(curve.length, length_limit)
            self.assert_quadratic_curve(curve, loaded.results[surface.id].face, height=6.)
        self.assertFalse(loaded.link_issues)
