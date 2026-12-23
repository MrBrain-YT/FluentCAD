"""Native Thicken validates spline-rim prisms independent of UV frame."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import convert_snapshot
from UI.model.planar_patch_loops import patch_with_native_holes
from UI.model.planar_prism_metrics import native_closed_volume, native_face_area, planar_prism_matches
from UI.model.planar_spline_patch import PLANAR_SPLINE_BOUNDARY
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (
    BOUNDARY_PATCH_KIND, THICKEN_KIND, SurfaceBody, boundary_patch_references, patch_boundary_edges,
    planar_thicken,
)
from test_planar_patch_loops import rectangle
from test_planar_spline_patch import integrated_area


def periodic_edge():
    return cad.Edge.make_spline([(6., 0., 0.), (2., 4., 0.), (-3., 3., 0.),
                                  (-5., -1., 0.), (-1., -4., 0.), (4., -3., 0.)],periodic=True)


def independently_integrated_volume(solid):
    props = GProp_GProps()
    error = BRepGProp.VolumePropertiesGK_s(solid.wrapped,props,1.e-7,True,False,False,False,False)
    if not 0. <= error <= 1.e-7:
        raise AssertionError('Expected bounded integration error.')
    return props.Mass()


class PlanarSplineThickenTest(unittest.TestCase):
    def assert_thickness(self, surface, thick, distance, symmetric=False):
        self.assertTrue(thick.is_valid)
        self.assertEqual(len(thick.solids()),1)
        exact_area = integrated_area(surface.face)
        self.assertAlmostEqual(independently_integrated_volume(thick),exact_area*abs(distance),places=5)
        origin = surface.face.center()
        normal = surface.face.normal_at()
        planar = [face for face in thick.faces() if face.geom_type == cad.GeomType.PLANE
                  and abs(face.normal_at().dot(normal)) > .999999]
        self.assertEqual(len(planar),2)
        limits = sorted((face.center()-origin).dot(normal) for face in planar)
        expected = (-distance*.5, distance*.5) if symmetric else tuple(sorted((0.,distance)))
        for got,want in zip(limits,expected,strict=True):
            self.assertAlmostEqual(got,want,places=6)

    def test_periodic_rim_with_adaptive_native_volume_in_both_directions_and_symmetric(self):
        source = patch_boundary_edges([periodic_edge()],spline=True)
        for thickness,symmetric in ((3.,False),(-2.,False),(4.,True)):
            with self.subTest(thickness=thickness,symmetric=symmetric):
                result = planar_thicken(source,thickness,symmetric)
                self.assert_thickness(source,result,thickness,symmetric)

    def test_rigid_tilt_and_shift_do_not_invalidate_closed_native_prism(self):
        pose = cad.Location((28., -11., 8.), (44., -31., 72.))
        source = patch_boundary_edges([periodic_edge().moved(pose)],spline=True,body_location=pose)
        result = planar_thicken(source,2.5)
        self.assert_thickness(source,result,2.5)
        self.assertAlmostEqual(native_face_area(source.face),integrated_area(source.face),places=6)

    def test_closed_periodic_hole_keeps_a_true_opening_and_native_volume(self):
        surface = patch_with_native_holes([*rectangle(-9.,-7.,20.,14.).edges(),periodic_edge()])
        solid = planar_thicken(surface,2.,True)
        self.assert_thickness(surface,solid,2.,True)
        self.assertFalse(solid.is_inside((0.,0.,0.)))
        self.assertTrue(solid.is_inside((8.,0.,0.)))
        self.assertFalse(solid.is_inside((8.,0.,2.)))
        caps = [face for face in solid.faces() if face.geom_type == cad.GeomType.PLANE and face.inner_wires()]
        self.assertEqual(len(caps),2)

    def test_volume_guard_still_rejects_mismatched_prescription_and_invalid_integral(self):
        source = patch_boundary_edges([periodic_edge()],spline=True)
        result = planar_thicken(source,2.)
        self.assertTrue(planar_prism_matches(source.face,result,2.))
        self.assertFalse(planar_prism_matches(source.face,result,2.1))
        with patch('UI.model.planar_prism_metrics.native_closed_volume',return_value=float('nan')):
            with self.assertRaisesRegex(ValueError,'requested thickness'):
                planar_thicken(source,2.)
        square = SurfaceBody(cad.Face(rectangle()))
        with patch('UI.model.planar_prism_metrics.native_closed_volume',side_effect=AssertionError('not spline')):
            self.assertAlmostEqual(planar_thicken(square,2.).volume,280.)

    def test_exact_patch_and_thicken_round_trip_and_preserve_source_body(self):
        face = cad.Face(cad.Wire([periodic_edge()]))
        original = cad.Solid.extrude(face,(0.,0.,-4.))
        graph = convert_snapshot(original,[],[],[])
        top = max(graph.latest_solid.faces(),key=lambda item:item.center().Z)
        indices = [i for i,edge in enumerate(graph.latest_solid.edges())
                   if any(edge.is_same(other) for other in top.edges())]
        self.assertEqual(len(indices),1)
        parent, refs = boundary_patch_references(graph,indices,curved=True)
        patch_step = Feature.create('Native spline rim',BOUNDARY_PATCH_KIND,
                                    {'edges':refs,PLANAR_SPLINE_BOUNDARY:True},parent)
        sheet = graph.inserting(len(graph.features),[patch_step])
        thick = Feature.create('Thicken Native Rim',THICKEN_KIND,
                               {'base_id':parent,'thickness':3.,'symmetric':False},patch_step.id)
        result = sheet.inserting(len(sheet.features),[thick])
        self.assertEqual(len(result.latest_solid.solids()),2)
        expected = sorted((integrated_area(top)*4.,integrated_area(top)*3.))
        for got,want in zip(sorted(native_closed_volume(body) for body in result.latest_solid.solids()),expected,strict=True):
            self.assertAlmostEqual(got,want,places=5)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'adaptive-thicken.fcad'
            save_snapshot(path,result.latest_solid,[],[],feature_graph=result)
            # A fully planar periodic basis must not be resegmented at
            # its near-coincident seam after the BRep is deserialized.
            with patch('UI.model.planar_spline_patch._finite_bezier_spans',
                       side_effect=AssertionError('Periodic planar support must not be split')):
                *_, reopened = load_snapshot(path,include_feature_graph=True)
            self.assertEqual(reopened.to_data(),result.to_data())
            self.assertEqual(len(reopened.latest_solid.solids()),2)
