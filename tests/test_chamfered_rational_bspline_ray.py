"""Directed hits preserve the actual finite native chamfer, with no snapping."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.TopAbs import TopAbs_ON

from UI.model.sketch_chamfered_bspline_point_projection import chamfered_rational_bspline_point_trim
from UI.model.sketch_chamfered_bspline_ray import forward_chamfered_rational_bspline_point as forward
from UI.model.sketch_rational_bspline_ray import forward_rational_bspline_point
from test_chamfered_rational_bspline_point_projection import FULL, TRIMMED
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_sketch_rational_bspline_point_projection import chart, face
from test_spline_projection_openings import with_openings


def lerp(a,b,t):
    return tuple(x+t*(y-x) for x,y in zip(a,b,strict=True))


class ChamferedRationalBSplineRayTest(TestCase):
    def assert_hit(self,surface,target,uv,direction,role):
        exact=cad.Vector(surface.Value(*uv).Coord())
        axis=cad.Vector(direction).normalized()
        hit=forward(exact-axis*3.1,direction,target)
        self.assertAlmostEqual(hit.distance,3.1,places=8)
        self.assertLess((hit.point-exact).length,2.e-8)
        self.assertEqual(hit.role,role)
        for actual,expected in zip(hit.uv,uv,strict=True):
            self.assertAlmostEqual(actual,expected,places=8)
        return hit

    def test_interior_and_native_knot_are_verified_from_oblique_forward_ray(self):
        surface=chart()
        target=polygonal_face(surface,TRIMMED)
        for uv in ((2.65,.18),(3.3,.47),(4.5,.31)):
            for oriented in (target,-target):
                with self.subTest(uv=uv,orientation=oriented.wrapped.Orientation()):
                    self.assert_hit(surface,oriented,uv,(.12,-.17,-2.),
                                    'chamfered-rational-bspline-ray-interior')

    def test_actual_diagonal_and_endpoints_have_finite_native_roles(self):
        surface=chart()
        for polygon in (FULL,TRIMMED):
            target=polygonal_face(surface,polygon)
            for station,role in ((.37,'outer-chamfer'),(0.,'u-max/outer-chamfer'),(1.,'v-max/outer-chamfer')):
                with self.subTest(polygon=polygon,station=station):
                    uv=lerp(*polygon[2:4],station)
                    self.assert_hit(surface,target,uv,(0.,0.,-1.),role)

    def test_deleted_corner_and_diagonal_extension_are_misses_not_nearest_feet(self):
        surface=chart()
        target=polygonal_face(surface,TRIMMED)
        for uv in ((5.5,2.1),(5.96,.6),lerp(*TRIMMED[2:4],-.04),lerp(*TRIMMED[2:4],1.04)):
            with self.subTest(uv=uv):
                exact=cad.Vector(surface.Value(*uv).Coord())
                source=exact+cad.Vector(0,0,3.)
                self.assertGreater(target.distance_to(cad.Vertex(*exact)),.01)
                legacy=forward_rational_bspline_point(source,(0,0,-1),face(surface))
                self.assertLess((legacy.point-exact).length,2.e-8)
                with self.assertRaisesRegex(ValueError,'no verified hit'):
                    forward(source,(0,0,-1),target)

    def test_signed_material_refuses_a_kernel_tolerance_hit_beyond_diagonal(self):
        surface=chart()
        target=polygonal_face(surface,TRIMMED)
        u,v=lerp(*TRIMMED[2:4],.43)
        v+=1.e-9
        point=cad.Vector(surface.Value(u,v).Coord())
        # Deliberately adversarial native witness: a tiny outside extension
        # can be ON under shape tolerance, yet not retained by the pcurve.
        with patch('UI.model.sketch_rational_surface_ray.IntCurvesFace_ShapeIntersector') as cls:
            witness=cls.return_value
            witness.IsDone.return_value=True
            witness.NbPnt.return_value=1
            witness.UParameter.return_value=u
            witness.VParameter.return_value=v
            witness.WParameter.return_value=2.
            witness.State.return_value=TopAbs_ON
            with self.assertRaisesRegex(ValueError,'no verified hit'):
                forward(point+cad.Vector(0,0,2.),(0,0,-1),target)
            witness.Perform.assert_called_once()

    def test_native_placement_keeps_the_same_diagonal_and_world_ray(self):
        surface=chart()
        target=polygonal_face(surface,TRIMMED)
        uv=lerp(*TRIMMED[2:4],.48)
        before=self.assert_hit(surface,target,uv,(.12,-.1,-1.),'outer-chamfer')
        translation=cad.Vector(13.,-4.,5.)
        placed=target.rotate(cad.Axis.X,19.).translate(translation)
        point=before.point.rotate(cad.Axis.X,19.)+translation
        direction=cad.Vector(.12,-.1,-1.).normalized().rotate(cad.Axis.X,19.)
        witness=chamfered_rational_bspline_point_trim(target)
        self.assertEqual(chamfered_rational_bspline_point_trim(placed),witness)
        after=forward(point-direction*2.7,direction,placed,expected=witness)
        self.assertLess((after.point-point).length,2.e-8)
        self.assertAlmostEqual(after.distance,2.7,places=8)
        self.assertEqual(after.role,'outer-chamfer')

    def test_older_modes_and_nonidentical_trim_never_share_direction_witness(self):
        surface=chart()
        target=polygonal_face(surface,TRIMMED)
        witness=chamfered_rational_bspline_point_trim(target)
        uv=(2.65,.18)
        point=cad.Vector(surface.Value(*uv).Coord())
        source=point+cad.Vector(0,0,2.)
        changed=polygonal_face(surface,(*TRIMMED[:2],(5.82,.54),*TRIMMED[3:]))
        self.assert_hit(surface,changed,uv,(0,0,-1),'chamfered-rational-bspline-ray-interior')
        with self.assertRaisesRegex(ValueError,'original outer chamfer'):
            forward(source,(0,0,-1),changed,expected=witness)
        with self.assertRaisesRegex(ValueError,'proper weighted B-spline subtrim'):
            forward_rational_bspline_point(source,(0,0,-1),target,subtrim=True)
        for unsupported in (face(surface),with_openings(target,((2.44,2.66,-.8,-.4),))):
            with self.assertRaisesRegex(ValueError,'one native chamfer and no inner openings'):
                forward(source,(0,0,-1),unsupported,expected=witness)

    def test_backward_zero_distance_and_tangent_directions_are_refused(self):
        surface=chart()
        target=polygonal_face(surface,TRIMMED)
        point=cad.Vector(surface.Value(2.7,.2).Coord())
        with self.assertRaisesRegex(ValueError,'no verified hit'):
            forward(point+cad.Vector(0,0,2.),(0,0,1),target)
        with self.assertRaisesRegex(ValueError,'Could not verify|no verified hit'):
            forward(point,(0,0,-1),target)
        with self.assertRaisesRegex(ValueError,'single forward intersection'):
            forward(point-cad.Vector(0,8.,0),(0,1,0),target)
        with self.assertRaisesRegex(ValueError,'finite nonzero'):
            forward(point,(0,0,0),target)
