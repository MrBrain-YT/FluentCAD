"""One real rectangular opening and one real diagonal bound a native B-spline."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopAbs import TopAbs_ON

from UI.model.sketch_chamfered_bspline_point_projection import (
    closest_chamfered_rational_bspline_point, closest_opened_chamfered_bspline_point as closest,
    opened_chamfered_bspline_trim, validate_opened_chamfered_bspline_trim,
)
from UI.model.sketch_chamfered_bspline_ray import (
    forward_chamfered_rational_bspline_point, forward_opened_chamfered_bspline_point as ray,
)
from test_chamfered_rational_bspline_point_projection import TRIMMED, bevel_query
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_sketch_rational_bspline_point_projection import chart, normal_query
from test_spline_projection_openings import with_openings


OPENING=(2.65,3.54,-.54,.48)
SHIFTED_OPENING=(2.66,3.55,-.49,.51)


def design(hole=OPENING, *, surface=None, polygon=TRIMMED):
    surface=surface if surface is not None else chart()
    return surface,with_openings(polygonal_face(surface,polygon),(hole,))


def opening_station(surface,uv,axis,side=.06):
    point,du,dv=gp_Pnt(),gp_Vec(),gp_Vec()
    surface.D1(*uv,point,du,dv)
    u,v=cad.Vector(du.Coord()),cad.Vector(dv.Coord())
    normal=u.cross(v).normalized()
    across=v.cross(normal) if axis=='u' else normal.cross(u)
    expected=cad.Vector(point.Coord())
    return expected,expected+across.normalized()*side+normal*.075


class OpenedChamferedBSplineProjectionTest(TestCase):
    def assert_nearest(self,support,query,point,uv,role):
        foot=closest(query,support)
        self.assertLess((foot.point-point).length,2.e-8)
        self.assertAlmostEqual(support.distance_to(cad.Vertex(*query)),(query-point).length,places=7)
        self.assertEqual(foot.role,role)
        for actual,expected in zip(foot.uv,uv,strict=True):
            self.assertAlmostEqual(actual,expected,places=8)
        return foot

    def assert_ray(self,surface,support,uv,role):
        point=cad.Vector(surface.Value(*uv).Coord())
        direction=cad.Vector(.12,-.16,-1.).normalized()
        hit=ray(point-direction*2.7,direction,support)
        self.assertLess((hit.point-point).length,2.e-8)
        self.assertAlmostEqual(hit.distance,2.7,places=8)
        self.assertEqual(hit.role,role)
        return hit

    def test_metric_foot_on_finite_opening_wall_and_distinct_outer_diagonal(self):
        surface,support=design()
        for u,side,role in ((OPENING[0],.07,'opening-u-min'),(OPENING[1],-.07,'opening-u-max')):
            uv=(u,.08)
            point,query=opening_station(surface,uv,'u',side)
            with self.subTest(role=role):
                self.assert_nearest(support,query,point,uv,role)
                on_full=closest_chamfered_rational_bspline_point(query,polygonal_face(surface,TRIMMED))
                self.assertGreater((on_full.point-point).length,.05)
        uv,expected,query=bevel_query(surface,*TRIMMED[2:4],.37)
        self.assert_nearest(support,query,expected,uv,'outer-chamfer')

    def test_metric_does_not_invent_wall_along_extended_hole_sides(self):
        surface,support=design()
        for uv in ((OPENING[0],.88),(OPENING[1],1.53),(4.5,OPENING[2]),(3.3,1.25)):
            expected,query=normal_query(surface,uv,.11)
            with self.subTest(uv=uv):
                self.assert_nearest(support,query,expected,uv,'chamfered-rational-bspline-interior')

    def test_hole_wall_crossing_a_native_knot_is_one_foot_not_a_tie(self):
        surface,support=design()
        uv=(3.3,OPENING[2])
        point,query=opening_station(surface,uv,'v')
        for oriented in (support,-support):
            self.assert_nearest(oriented,query,point,uv,'opening-v-min')
            self.assert_ray(surface,oriented,uv,'opening-v-min')

    def test_equal_foot_candidates_on_distinct_real_hole_walls_are_rejected(self):
        surface=chart()
        for i in range(1,surface.NbUPoles()+1):
            for j in range(1,surface.NbVPoles()+1):
                old=surface.Pole(i,j)
                surface.SetPole(i,j,gp_Pnt(old.X(),old.Y(),0.))
        hole=(2.47,2.77,-.65,.55)
        _,support=design(hole,surface=surface)
        left,right=(cad.Vector(surface.Value(u,.0).Coord()) for u in hole[:2])
        query=(left+right)*.5+cad.Vector(0,0,.2)
        self.assertAlmostEqual((query-left).length,(query-right).length,places=12)
        self.assertAlmostEqual(support.distance_to(cad.Vertex(*query)),(query-left).length,places=8)
        with self.assertRaisesRegex(ValueError,'certify one closest point'):
            closest(query,support)

    def test_directed_hit_on_both_boundaries_and_miss_through_either_cut(self):
        surface,support=design()
        self.assert_ray(surface,support,(2.65,.08),'opening-u-min')
        self.assert_ray(surface,support,(2.65,.88),'chamfered-rational-bspline-ray-interior')
        bevel,_,_=bevel_query(surface,*TRIMMED[2:4],.44)
        self.assert_ray(surface,support,bevel,'outer-chamfer')
        for uv in ((3.05,.08),(5.4,2.1),(5.92,.1)):
            with self.subTest(uv=uv):
                point=cad.Vector(surface.Value(*uv).Coord())
                self.assertGreater(support.distance_to(cad.Vertex(*point)),.01)
                with self.assertRaisesRegex(ValueError,'no verified hit'):
                    ray(point+cad.Vector(0,0,2.),(0,0,-1),support)

    def test_a_kernel_near_opening_wall_on_hit_is_not_treated_as_material(self):
        surface,support=design()
        u,v=OPENING[0]+1.e-12,.06
        p=cad.Vector(surface.Value(u,v).Coord())
        with patch('UI.model.sketch_rational_surface_ray.IntCurvesFace_ShapeIntersector') as cls:
            witness=cls.return_value
            witness.IsDone.return_value=True
            witness.NbPnt.return_value=1
            witness.UParameter.return_value=u
            witness.VParameter.return_value=v
            witness.WParameter.return_value=2.
            witness.State.return_value=TopAbs_ON
            with self.assertRaisesRegex(ValueError,'no verified hit'):
                ray(p+cad.Vector(0,0,2.),(0,0,-1),support)
            witness.Perform.assert_called_once()

    def test_record_rejects_moved_hole_diagonal_or_invalid_normalized_shape(self):
        surface,original=design()
        _,changed_hole=design(SHIFTED_OPENING)
        _,changed_edge=design(polygon=(*TRIMMED[:2],(5.82,.54),*TRIMMED[3:]))
        trimmed_without_hole=polygonal_face(surface,TRIMMED)
        witness=opened_chamfered_bspline_trim(original)
        self.assertEqual(set(witness),{'outer','opening'})
        moved=original.rotate(cad.Axis.X,19.).translate((8.,-3.,5.))
        self.assertEqual(opened_chamfered_bspline_trim(moved),witness)
        point,query=normal_query(surface,(3.4,.91),.2)
        for unsupported in (changed_hole,changed_edge):
            with self.assertRaisesRegex(ValueError,'original outer chamfer and rectangular opening'):
                closest(query,unsupported,expected=witness)
            with self.assertRaisesRegex(ValueError,'original outer chamfer and rectangular opening'):
                ray(point+cad.Vector(0,0,2.),(0,0,-1),unsupported,expected=witness)
        self.assert_point_domain_rejects_original_modes(query,original,trimmed_without_hole)
        malformed=deepcopy(witness)
        malformed['opening'][0]=True
        outside=deepcopy(witness)
        outside['opening']=[90_000_000,92_000_000,85_000_000,89_000_000]
        for record in (None,malformed,outside,{**witness,'extra':True}):
            with self.subTest(record=record),self.assertRaises(ValueError):
                validate_opened_chamfered_bspline_trim(record)

    def assert_point_domain_rejects_original_modes(self,query,opened,closed):
        with self.assertRaisesRegex(ValueError,'no inner openings'):
            closest_chamfered_rational_bspline_point(query,opened)
        with self.assertRaisesRegex(ValueError,'no inner openings'):
            forward_chamfered_rational_bspline_point(query,(0,0,-1),opened)
        with self.assertRaisesRegex(ValueError,'one rectangular opening'):
            closest(query,closed)

    def test_second_opening_is_not_adopted(self):
        surface=chart()
        support=with_openings(polygonal_face(surface,TRIMMED),(OPENING,(4.1,4.4,-.79,-.56)))
        query=cad.Vector(surface.Value(4.4,.3).Coord())+cad.Vector(0,0,.2)
        for check in (opened_chamfered_bspline_trim,lambda face: closest(query,face),
                      lambda face: ray(query,(0,0,-1),face)):
            with self.assertRaisesRegex(ValueError,'one rectangular opening'):
                check(support)
