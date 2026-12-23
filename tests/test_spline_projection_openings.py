"""Directed rational projection may traverse the trim, never a native opening."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.TopoDS import TopoDS

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_iso_vector import (
    HOLED_AFFINE_SPLINE_MODE, HOLED_SPLINE_VECTOR_ARCHIVE, HOLED_WEIGHTED_SPLINE_MODE, project_line_to_spline_iso,
)
from UI.model.spline_projection_openings import opened_spline_support
from test_conic_spline_vector_projection import ellipse_features
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_spline_iso_vector import patch
from test_weighted_spline_projection import weighted_patch


def with_openings(face, windows=((.475, .525, .475, .525), (.625, .65, .355, .385))):
    surface = BRep_Tool.Surface_s(face.wrapped)
    builder = BRepBuilderAPI_MakeFace(face.wrapped)
    for window in windows:
        wire = cad.Face(BRepBuilderAPI_MakeFace(surface, *window, 1.e-7).Face()).outer_wire()
        builder.Add(TopoDS.Wire_s(wire.wrapped.Reversed()))
    result = cad.Face(builder.Face())
    if not result.is_valid or len(result.inner_wires()) != len(windows):
        raise AssertionError('The fixture must have valid native pcurve openings.')
    return result


class OpenedSplineProjectionTest(unittest.TestCase):
    def assert_locus(self, cutter, projected, target):
        adaptor = BRepAdaptor_Surface(target.wrapped, True)
        for i in range(25):
            p = cutter.position_at(i / 24.)
            witness = adaptor.Value(p.X / 6., p.Y / 6.)
            self.assertLess(projected.distance_to(cad.Vertex(*witness.Coord())), 2.e-7)
            self.assertGreater(p.Z, witness.Z())

    def test_native_rectangular_openings_keep_both_chart_types_and_directed_cutter_loci(self):
        for weighted, target in ((False, with_openings(patch(False))), (True, with_openings(weighted_patch(knots=True)))):
            with self.subTest(weighted=weighted):
                before = _brep(target)
                support, boxes = opened_spline_support(target)
                self.assertEqual(len(boxes), 2)
                self.assertTrue(all(abs(a - b) < 1.e-8 for a, b in zip(support.trim, (.3, .7, .3, .7))))
                line = cad.Edge.make_line((1.85, 3.8, 5.), (4.15, 3.55, 5.)).reversed()
                wide = cad.Edge.make_circle(.59, cad.Plane(origin=(3., 3., 5.)))
                bezier = cad.Edge.make_bezier((1.9, 3.8, 5.), (3., 4.12, 5.), (4.1, 3.6, 5.),
                                              weights=[1., 1.65, .9])
                for source in (line, wide, bezier):
                    shape = project_line_to_spline_iso(source, target, (0., 0., -1.), weighted_chart=weighted,
                                                        preserve_holes=True, conic_source=source.is_closed)
                    self.assertEqual(shape.is_closed, source.is_closed)
                    self.assert_locus(source, shape, target)
                    p = source.position_at(0.)
                    self.assertLess((shape.position_at(0.) - cad.Vector(p.X, p.Y, shape.position_at(0.).Z)).length, 2.e-7)
                self.assertEqual(_brep(target), before)

    def test_hole_clearance_checks_interiors_and_touching_not_only_end_rays(self):
        target = with_openings(weighted_patch())
        for edge in (
            cad.Edge.make_line((1.85, 3.0, 5.), (4.15, 3.0, 5.)),
            cad.Edge.make_line((1.85, 3.15, 5.), (4.15, 3.15, 5.)),
            cad.Edge.make_bezier((1.85, 3.55, 5.), (3., 2.45, 5.), (4.15, 3.55, 5.), weights=[1., 1.4, 1.]),
            cad.Edge.make_circle(.2, cad.Plane(origin=(3.07, 3.0, 5.))),
        ):
            with self.subTest(source=edge.geom_type), self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
                project_line_to_spline_iso(edge, target, (0., 0., -1.), weighted_chart=True,
                                           preserve_holes=True, conic_source=edge.is_closed)
        line = cad.Edge.make_line((2., 3.8, 5.), (4., 3.8, 5.))
        with self.assertRaisesRegex(ValueError, 'rectangular trim'):
            project_line_to_spline_iso(line, target, (0., 0., -1.), weighted_chart=True)
        with self.assertRaisesRegex(ValueError, 'inner loops'):
            project_line_to_spline_iso(line, weighted_patch(), (0., 0., -1.), weighted_chart=True, preserve_holes=True)

    def test_opening_aware_link_archive_and_loss_recovery_on_source_edit(self):
        for face, expected in ((with_openings(patch(False)), HOLED_AFFINE_SPLINE_MODE),
                               (with_openings(weighted_patch(knots=True)), HOLED_WEIGHTED_SPLINE_MODE)):
            with self.subTest(expected=expected), TemporaryDirectory() as loc:
                graph, root, plane, source, index = ellipse_features(face)
                sketch = graph.results[source.id]
                (name, original), = named_surface_projection_curves(sketch)
                link, preview = make_surface_projection(source.id, sketch, name, root.id, graph.latest_solid, index,
                                                        graph.body_names[root.id], (0., 0., -1.))
                self.assertEqual(link['direction_mode'], expected)
                self.assert_locus(original, preview.edges[0][1], graph.latest_solid.faces()[index])
                wrong = HOLED_AFFINE_SPLINE_MODE if expected == HOLED_WEIGHTED_SPLINE_MODE else HOLED_WEIGHTED_SPLINE_MODE
                with self.assertRaises(SurfaceProjectionReferenceLost):
                    make_surface_projection(source.id, sketch, name, root.id, graph.latest_solid, index,
                                            graph.body_names[root.id], (0., 0., -1.), preserve_affine_spline=wrong)
                to = Feature.create('Opening-aware projected loop', 'planar_sketch',
                                    {'entities': [], 'links': [link]}, plane.id)
                built = graph.inserting(len(graph.features), [to])
                path = Path(loc, 'holed-spline.fcad')
                save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
                self.assertEqual(archive_version(path), HOLED_SPLINE_VECTOR_ARCHIVE)
                loaded = load_snapshot(path, include_feature_graph=True)[-1]
                persisted_name = loaded.results[to.id].linked_edges[0][0]
                self.assertEqual(persisted_name, preview.edges[0][0])
                loaded.edit(source.id, parameters={**source.parameters, 'points': {'o': [3.38, 3.]}})
                (issue,) = lost_projections(loaded, to.id)
                self.assertEqual(issue.identifier, link['id'])
                self.assertEqual(loaded.results[to.id].linked_edges[0][0], persisted_name)
                loaded.edit(source.id, parameters=source.parameters)
                self.assertFalse(lost_projections(loaded, to.id))
                self.assertEqual(loaded.results[to.id].linked_edges[0][0], persisted_name)


def with_native_conic_hole(face, *, center=(.5, .5), radii=(.12, .12), rotation=0.):
    from math import cos, sin, tau

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.Geom2d import Geom2d_Circle, Geom2d_Ellipse
    from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt2d

    axis = gp_Ax2d(gp_Pnt2d(*center), gp_Dir2d(cos(rotation), sin(rotation)))
    curve = (Geom2d_Circle(axis, radii[0], True) if radii[0] == radii[1]
             else Geom2d_Ellipse(axis, *radii, True))
    native = BRep_Tool.Surface_s(face.wrapped)
    edge = BRepBuilderAPI_MakeEdge(curve, native, 0., tau).Edge()
    maker = BRepBuilderAPI_MakeFace(face.wrapped)
    hole = BRepBuilderAPI_MakeWire(edge).Wire()
    maker.Add(TopoDS.Wire_s(hole.Reversed()))
    result = maker.Face()
    if not BRepLib.BuildCurves3d_s(result):
        raise AssertionError('The fixture must have valid native conic trimming geometry.')
    built = cad.Face(result)
    if not built.is_valid:
        raise AssertionError('The fixture must be a valid spline face with a native opening.')
    return built


class NativeConicOpeningProjectionTest(unittest.TestCase):
    def test_exact_circle_box_corner_is_not_mistaken_for_the_hole(self):
        from UI.model.spline_projection_openings import EllipticOpening

        target = with_native_conic_hole(weighted_patch(knots=True))
        before = _brep(target)
        _, (opening,) = opened_spline_support(target)
        self.assertIsInstance(opening, EllipticOpening)
        # Both endpoints lie in the conservative box. Every point of the
        # ray-transverse segment lies above the disk's support line.
        u0, v0 = .59, .611
        u1, v1 = .611, .59
        source = cad.Edge.make_line((6*u0, 6*v0, 5.), (6*u1, 6*v1, 5.)).reversed()
        self.assertFalse(opening.bounds.separates(((u0, v0), (u1, v1))))
        result = project_line_to_spline_iso(source, target, (0., 0., -1.), weighted_chart=True, preserve_holes=True)
        OpenedSplineProjectionTest.assert_locus(self, source, result, target)
        self.assertEqual(_brep(target), before)

    def test_rotated_ellipse_clearance_uses_native_axes_and_rejects_tangency(self):
        from math import cos, sin, sqrt
        from UI.model.spline_projection_openings import EllipticOpening

        angle = .62
        a, b = .14, .06
        x, y = (cos(angle), sin(angle)), (-sin(angle), cos(angle))
        target = with_native_conic_hole(patch(True), radii=(a, b), rotation=angle)
        _, (opening,) = opened_spline_support(target)
        self.assertIsInstance(opening, EllipticOpening)
        self.assertEqual(opening.radii, (a, b))

        def source(relative_height):
            # Two distinct stations on a line parallel to the native
            # major axis. The midpoint tangency is not an endpoint.
            return cad.Edge.make_line(*[
                (6*(.5 + t*x[0] + relative_height*y[0]), 6*(.5 + t*x[1] + relative_height*y[1]), 5.)
                for t in (-.11, .13)
            ])

        safe = source(b * 1.035)
        projected = project_line_to_spline_iso(safe, target, (0., 0., -1.), preserve_holes=True)
        OpenedSplineProjectionTest.assert_locus(self, safe, projected, target)
        with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
            project_line_to_spline_iso(source(b), target, (0., 0., -1.), preserve_holes=True)
        with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
            project_line_to_spline_iso(source(b * .96), target, (0., 0., -1.), preserve_holes=True)
        self.assertTrue(opening.separates(((.5 + (a*1.1*x[0] + b*y[0])/sqrt(2.),
                                            .5 + (a*1.1*x[1] + b*y[1])/sqrt(2.)),)))


def with_native_polygon_hole(face, vertices):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.GCE2d import GCE2d_MakeSegment
    from OCP.gp import gp_Pnt2d

    support = BRep_Tool.Surface_s(face.wrapped)
    wire = BRepBuilderAPI_MakeWire()
    for a, b in zip(vertices, (*vertices[1:], vertices[0]), strict=True):
        pcurve = GCE2d_MakeSegment(gp_Pnt2d(*a), gp_Pnt2d(*b)).Value()
        wire.Add(BRepBuilderAPI_MakeEdge(pcurve, support).Edge())
    boundary = wire.Wire()
    maker = BRepBuilderAPI_MakeFace(face.wrapped)
    maker.Add(TopoDS.Wire_s(boundary.Reversed()))
    result = maker.Face()
    if not BRepLib.BuildCurves3d_s(result):
        raise AssertionError('The fixture must have valid native polygonal trimming geometry.')
    built = cad.Face(result)
    if not built.is_valid:
        raise AssertionError('The fixture must be a valid spline face with a polygonal opening.')
    return built


class ConvexOpeningProjectionTest(unittest.TestCase):
    def test_exact_native_convex_opening_certifies_cut_across_unused_box_corner(self):
        from UI.model.spline_projection_openings import ConvexOpening

        vertices = ((.38, .5), (.5, .38), (.62, .5), (.5, .62))
        target = with_native_polygon_hole(weighted_patch(knots=True), vertices)
        _, (opening,) = opened_spline_support(target)
        self.assertIsInstance(opening, ConvexOpening)
        self.assertEqual(len(opening.planes), 4)

        def tool(left, right):
            return cad.Edge.make_line((6*left[0], 6*left[1], 5.), (6*right[0], 6*right[1], 5.))

        good = ((.53, .61), (.61, .53))
        self.assertFalse(opening.bounds.separates(good))
        self.assertTrue(opening.separates(good))
        edge = tool(*good)
        projected = project_line_to_spline_iso(edge, target, (0., 0., -1.), weighted_chart=True, preserve_holes=True)
        OpenedSplineProjectionTest.assert_locus(self, edge, projected, target)
        for endpoints in (((.52, .6), (.6, .52)), ((.43, .6), (.61, .44))):
            with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
                project_line_to_spline_iso(tool(*endpoints), target, (0., 0., -1.),
                                           weighted_chart=True, preserve_holes=True)

    def test_linear_concave_opening_conserves_requested_locus_in_reentrant_corner(self):
        from UI.model.spline_projection_openings import ConcaveOpening

        vertices = ((.40, .40), (.60, .40), (.60, .48), (.48, .48), (.48, .60), (.40, .60))
        for weighted, face in ((False, patch(False)), (True, weighted_patch(knots=True))):
            with self.subTest(weighted=weighted):
                target = with_native_polygon_hole(face, vertices)
                prior = _brep(target)
                _, (opening,) = opened_spline_support(target)
                self.assertIsInstance(opening, ConcaveOpening)
                self.assertEqual(len(opening.triangles), len(vertices) - 2)
                edge = cad.Edge.make_line((3.1, 3.5, 5.), (3.5, 3.1, 5.))
                self.assertFalse(opening.bounds.separates(((3.1/6., 3.5/6.), (3.5/6., 3.1/6.))))
                projected = project_line_to_spline_iso(edge, target, (0., 0., -1.), weighted_chart=weighted, preserve_holes=True)
                OpenedSplineProjectionTest.assert_locus(self, edge, projected, target)
                # Endpoints lie outside the arms, but the interior crosses
                # the lower branch of the true reentrant wire.
                unsafe = cad.Edge.make_line((2., 2.67, 5.), (4.1, 2.67, 5.))
                with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
                    project_line_to_spline_iso(unsafe, target, (0., 0., -1.), weighted_chart=weighted, preserve_holes=True)
                self.assertEqual(_brep(target), prior)

    def test_triangle_certificate_refuses_ambiguous_intersections_and_touching(self):
        from UI.model.concave_spline_hole import certified_concave_triangles

        crossed = ((.4, .4), (.6, .59), (.58, .41), (.39, .6))
        weak = ((.4, .4), (.5, .4), (.6, .4), (.6, .6), (.4, .6))
        self.assertEqual(certified_concave_triangles(crossed, 1.e-9), ())
        self.assertEqual(certified_concave_triangles(weak, 1.e-9), ())
        vertices = ((.40, .40), (.60, .40), (.60, .48), (.48, .48), (.48, .60), (.40, .60))
        self.assertTrue(certified_concave_triangles(vertices, 1.e-9))
        self.assertTrue(certified_concave_triangles(vertices[::-1], 1.e-9))
        target = with_native_polygon_hole(patch(False), vertices)
        tangent = cad.Edge.make_line((2.88, 3.02, 5.), (2.88, 3.55, 5.))
        with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
            project_line_to_spline_iso(tangent, target, (0., 0., -1.), preserve_holes=True)
