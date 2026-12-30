"""Physical through holes in walls built from native trimmed T-mesh faces."""
from math import cos, sin, tau
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.Geom2d import Geom2d_Circle
from OCP.GeomAbs import GeomAbs_Line
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT, TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Vec

from UI.model.form_plane import build_form_plane, form_chart
from UI.model.form_plane_t_mesh import create_t_mesh, move_t_mesh_anchors
from UI.model.form_t_trim import trim_face
from UI.model.form_t_trim_thicken import certified_trimmed_wall
from UI.model.freeform_surface_offset import MAX_BREP_ERROR, certified_offset_source, freeform_offset
from UI.model.freeform_surface_thicken import freeform_thicken, independent_normal_volume
from UI.model.polygonal_spline_offset import _from_pcurve
from test_form_plane_t_mesh import SEGMENTS, base
from test_round_face_modifications import _brep


RECTANGLE = [[.2, .2], [.4, .2], [.4, .4], [.2, .4]]
TRIANGLE = [[.53, .55], [.8, .65], [.63, .88]]


def _mesh(rise=0.):
    args = {'origin': [0., 0., 0.], 'span': [12., 14.], 'spans': [2, 2], 'heights': [0.] * 25}
    mesh = create_t_mesh(args, [{'axis': 'u', 'at': .25, 'from': 0., 'to': .5}])
    if rise:
        mesh = move_t_mesh_anchors(mesh, form_chart(mesh).t_mesh.junctions, (0., 0., rise))
    return build_form_plane(mesh).face


class TrimmedFormThickenTest(TestCase):
    def assert_wall(self, source, wall, low, high, *, kept, removed):
        self.assertIsInstance(wall, cad.Solid)
        self.assertTrue(wall.is_valid)
        self.assertTrue(BRepCheck_Analyzer(wall.wrapped, True, False, True).IsValid())
        self.assertEqual(len(wall.shells()), 1)
        count = len(source.edges())
        self.assertEqual((len(wall.faces()), len(wall.edges()), len(wall.vertices())), (count+2, 3*count, 2*count))
        self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) <= MAX_BREP_ERROR for edge in wall.edges()))

        def segments(face):
            result = []
            for wire in face.inner_wires():
                for edge in wire.edges():
                    curve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
                    self.assertEqual(curve.GetType(), GeomAbs_Line)
                    ends = (curve.FirstParameter(), curve.LastParameter())
                    result.append(sorted(tuple(round(x, 12) for x in curve.Value(t).Coord()) for t in ends))
            return sorted(result)

        caps = [face for face in wall.faces() if face.inner_wires()]
        self.assertEqual(len(caps), 2)
        for cap in caps:
            self.assertEqual(len(cap.inner_wires()), len(source.inner_wires()))
            self.assertEqual(segments(cap), segments(source))
        self.assertEqual(sum(f.geom_type == cad.GeomType.OFFSET for f in caps), int(low != 0.)+int(high != 0.))
        surface = BRepAdaptor_Surface(source.wrapped, True)
        sign = -1. if source.wrapped.Orientation() == TopAbs_REVERSED else 1.
        classifier = BRepClass3d_SolidClassifier(wall.wrapped)
        for uv in (*kept, *removed):
            p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            surface.D1(*uv, p, du, dv)
            n = np.cross(du.Coord(), dv.Coord())
            n *= sign/np.linalg.norm(n)
            for d in (low-.01, low+.001, (low+high)*.5, high-.001, high+.01):
                classifier.Perform(gp_Pnt(*(p.Coord()+d*n)), MAX_BREP_ERROR)
                self.assertEqual(classifier.State(), TopAbs_IN if uv in kept and low < d < high else TopAbs_OUT)
            if uv in kept:
                # Check both physical endpoints against the original normal,
                # independently of the shape classifier and volume test.
                for cap in caps:
                    same = cap.wrapped.Orientation() == source.wrapped.Orientation()
                    actual = BRepAdaptor_Surface(cap.wrapped).Value(*uv)
                    self.assertLessEqual(actual.Distance(gp_Pnt(*(p.Coord()+(high if same else low)*n))),
                                         MAX_BREP_ERROR)

    def test_signed_and_symmetric_two_openings_retain_uv_and_exact_planar_volume(self):
        source = trim_face(_mesh(), [RECTANGLE, TRIANGLE])
        before = _brep(source)
        triangle_area = .5*(.27*.33-.1*.1)
        for thickness, symmetric, lo, hi in ((.3, False, 0., .3), (-.2, False, -.2, 0.), (.6, True, -.3, .3)):
            with self.subTest(thickness=thickness):
                solid = freeform_thicken(source, thickness, symmetric=symmetric)
                self.assert_wall(source, solid, lo, hi, kept=((.1, .1), (.5, .5), (.79, .84)),
                                 removed=((.3, .3), (.65, .7)))
                self.assertAlmostEqual(solid.volume, 12.*14.*(1.-.04-triangle_area)*(hi-lo), places=7)
        self.assertEqual(_brep(source), before)

    def test_reversed_moved_deformed_support_matches_difference_of_normal_volumes(self):
        original = _mesh(.65)
        geometry = BRep_Tool.Surface_s(original.wrapped)
        window = cad.Face(BRepBuilderAPI_MakeFace(geometry, .2, .4, .2, .4, 1.e-7).Face())
        pose = cad.Location((21., -13., 7.), (27., -11., 42.))
        source = -trim_face(original, [RECTANGLE]).moved(pose)
        before = _brep(source)
        solid = freeform_thicken(source, -.25)
        self.assert_wall(source, solid, -.25, 0., kept=((.12, .13), (.53, .45)), removed=((.33, .29),))
        expected = [independent_normal_volume(certified_offset_source(-f.moved(pose)), -.25, 0., 12)
                    for f in (original, window)]
        props = GProp_GProps()
        self.assertLess(BRepGProp.VolumePropertiesGK_s(solid.wrapped, props, 1.e-8, True, True), 1.e-5)
        self.assertAlmostEqual(props.Mass(), expected[0]-expected[1], places=5)
        self.assertEqual(_brep(source), before)

    def test_concave_opening_retains_notch_on_deformed_multispan_chart(self):
        original = build_form_plane(create_t_mesh(base(edited=True), SEGMENTS)).face
        opening = [[.1, .2], [.6, .2], [.6, .3], [.2, .3], [.2, .6], [.1, .6]]
        source = trim_face(original, [opening, TRIANGLE])
        solid = freeform_thicken(source, .2, symmetric=True)
        self.assert_wall(source, solid, -.1, .1, kept=((.3, .4), (.48, .5)),
                         removed=((.42, .25), (.14, .52), (.65, .7)))

    def test_tilted_chart_preserves_all_32_edges_and_consecutive_straight_sides(self):
        polygon = [[.62+.23*cos(i*tau/32), .5+.23*sin(i*tau/32)] for i in range(32)]
        split = [[.1, .2], [.2, .2], [.3, .2], [.3, .4], [.1, .4]]
        source = trim_face(_mesh(), [split, polygon]).moved(cad.Location((3., -2., 4.), (20., -15., 30.)))
        wall = freeform_thicken(source, .2, symmetric=True)
        self.assert_wall(source, wall, -.1, .1, kept=((.34, .4), (.7, .85)), removed=((.2, .3), (.62, .5)))
        self.assertAlmostEqual(wall.volume, .2*12.*14.*(1.-.04-16*.23**2*sin(tau/32)), places=6)

    def test_invalid_distances_and_unsupported_sources_are_refused_without_mutation(self):
        original = _mesh(.5)
        source = trim_face(original, [RECTANGLE])
        before = _brep(source)
        limit = certified_offset_source(original).tube_distance
        for value, symmetric in ((True, False), (0., False), (.0004, False), (float('nan'), False), (.2, 1),
                                 (-.2, True), (-limit, False), (limit-.00001, False), (2.*limit, True),
                                 (10**400, True)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                freeform_thicken(source, value, symmetric=symmetric)
        with self.assertRaises(ValueError):
            freeform_offset(source, .2)
        with self.assertRaises(ValueError):
            certified_trimmed_wall(original)
        self.assertEqual(_brep(source), before)

    def test_circle_partial_outer_rectangle_and_excessive_tolerance_do_not_pass_as_form_holes(self):
        original = _mesh()
        surface = BRep_Tool.Surface_s(original.wrapped)
        circle = Geom2d_Circle(gp_Ax2d(gp_Pnt2d(.35, .45), gp_Dir2d(1., 0.)), .1)
        circular = cad.Wire([_from_pcurve(surface, circle, 0., tau)])
        rectangle = BRepBuilderAPI_MakeFace(surface, .2, .4, .2, .4, 1.e-7).Face()
        partial = BRepBuilderAPI_MakeFace(surface, .1, .9, .1, .9, 1.e-7).Face()
        for face, wire in ((original.wrapped, circular), (partial, cad.Face(rectangle).outer_wire())):
            maker = BRepBuilderAPI_MakeFace(face)
            maker.Add(TopoDS.Wire_s(wire.wrapped.Reversed()))
            source = cad.Face(maker.Face())
            self.assertTrue(source.is_valid)
            with self.assertRaises(ValueError):
                freeform_thicken(source, .2)
        bad = trim_face(original, [RECTANGLE])
        BRep_Builder().UpdateEdge(bad.inner_wires()[0].edges()[0].wrapped, .01)
        with self.assertRaises(ValueError):
            freeform_thicken(bad, .2)

    def test_wrong_hole_placement_or_inconsistent_volume_blocks_publication(self):
        original = _mesh()
        source = trim_face(original, [RECTANGLE])
        displaced = trim_face(original, [[[u+.3, v] for u, v in RECTANGLE]])
        wrong = freeform_thicken(displaced, .2)
        with self.assertRaises(ValueError):
            certified_trimmed_wall(source).verify(wrong, source, 0., .2)
        with patch('UI.model.form_t_trim_thicken._normal_volume', return_value=33.6):
            with self.assertRaisesRegex(ValueError, 'normal-volume'):
                freeform_thicken(source, .2)
