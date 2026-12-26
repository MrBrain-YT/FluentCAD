"""Preserve a reflex profile and separate native through bores in mesh export."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from test_mesh_convex_prism_quality import incidence
from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from test_mesh_polygon_ring_quality import wire
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_prism_native_cap import _review_native_loop_clearance
from UI.model.mesh_prism_outline import _local_cap, _strictly_inside
from UI.model.mesh_prism_quality import _review_prism, ring_prism_quality_grid
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


OUTER = np.asarray(((0.,0.),(10.,0.),(10.,5.),(5.,5.),(5.,10.),(0.,10.)))
BORES = (
    np.asarray(((1.,6.2),(3.4,6.1),(3.25,8.5),(1.2,8.7))),
    np.asarray(((6.5,1.3),(8.2,1.2),(8.55,3.8),(6.1,3.7))),
)
THIRD = np.asarray(((1.5,1.3),(3.3,1.5),(2.1,2.7)))


def tube(*, bores=BORES, direction=(0.,0.,3.8)):
    face = cad.Face(wire(OUTER), [wire(hole[::-1]) for hole in bores])
    return cad.Solid.extrude(face, direction)


class MeshConcaveMultiBoreQualityTest(TestCase):
    def assertClosedGenus(self, points, faces, holes):
        edges = incidence(faces)
        self.assertTrue(all(count == edges[b,a] == 1 for (a,b),count in edges.items()))
        self.assertEqual(len(points)-len(edges)//2+len(faces), 2-2*holes)
        self.assertEqual(len(points), len(np.unique(points,axis=0)))

    def test_exact_native_concave_outer_and_all_bores_in_two_poses(self):
        for bores in (BORES, (*BORES, THIRD)):
            part = tube(bores=bores)
            for pose in (cad.Location(), cad.Pos(4.,-7.,2.)*cad.Rot(23.,31.,-42.)):
                with self.subTest(holes=len(bores), pose=pose):
                    source = part.moved(pose)
                    snapshot = encode_body(source)
                    with self.assertRaises(UnsupportedRectangularMesh):
                        _review_prism(source, multiple=True)
                    reviewed = _review_prism(source, multiple=True, concave=True)
                    self.assertEqual(reviewed.ring_size, 6)
                    self.assertEqual(sorted(reviewed.hole_sizes), sorted(map(len,bores)))
                    count = len(OUTER) + sum(map(len,bores))
                    self.assertEqual(len(reviewed.base), count)
                    self.assertEqual(len(reviewed.native_cap), count+2*(len(bores)-1))
                    cap_area = 64.3575 if len(bores)==2 else 63.1575
                    self.assertAlmostEqual(reviewed.double_area/2., cap_area, places=7)
                    exact = ring_prism_quality_grid(source, '3mf', 5., 25., 2500, .04, math.radians(8.))
                    points, faces = exact
                    self.assertClosedGenus(points, faces, len(bores))
                    self.assertAlmostEqual(signed_volume(points[faces]-points[0]), source.volume, places=5)
                    for point in points[faces].mean(axis=1):
                        self.assertLess(source.distance_to(cad.Vertex(*point)), 2.e-6)
                    self.assertEqual(encode_body(source),snapshot)

    def test_hole_with_all_corners_inside_is_rejected_if_edge_crosses_notch(self):
        crossing = np.asarray(((6.7,4.2),(7.7,4.3),(4.1,7.8),(4.0,6.7)))
        xy = np.concatenate((OUTER, crossing, THIRD))
        xyz = np.column_stack((xy,np.zeros(len(xy))))
        axis = np.asarray((0.,0.,1.))
        chart = _local_cap(xyz,axis)
        self.assertTrue(all(_strictly_inside(chart[:6], q, 4.e-8) for q in chart[6:]))
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'edge crosses or touches'):
            _review_native_loop_clearance(xyz,6,axis,1.e-8,(4,3))

    def test_oblique_perforated_notch_cannot_enter_exact_route(self):
        source = tube(direction=(.3,-.25,3.8))
        before = encode_body(source)
        with self.assertRaises(UnsupportedRectangularMesh):
            ring_prism_quality_grid(source,'3mf',5.,10.1,2500,.04,math.radians(8.))
        self.assertEqual(encode_body(source),before)

    def test_quantized_exact_grid_and_public_export_preserve_three_cycles(self):
        source = tube()
        before = encode_body(source)
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    exact_points, exact_faces = ring_prism_quality_grid(
                        source,fmt,5.,10.1,2000,.04,math.radians(8.))
                    self.assertClosedGenus(exact_points,exact_faces,2)
                    self.assertEqual(len(exact_faces),456)
                    edge, aspect = edge_and_aspect(exact_points[exact_faces])
                    self.assertLessEqual(float(edge.max()),5.)
                    self.assertLessEqual(float(aspect.max()),10.1)
                    options = dict(format_name=fmt,max_edge_length=5.,max_aspect_ratio=10.1)
                    accepted = prepare_mesh(source,(0,),include_preview=True,**options)
                    mesh, = accepted.preview
                    path, = save_mesh(source,Path(loc,fmt),(0,),prepared=accepted,**options)
                    if fmt=='3mf':
                        _,points,faces = read_3mf(path)[0]
                        self.assertClosedGenus(points,faces,2)
                        actual = points[faces]
                    else:
                        actual = read_stl(path,fmt=='stl-ascii')
                        # STL stores triangle soup. Weld only exactly equal saved
                        # coordinates, so a rounded seam or T-junction cannot pass.
                        points, indices = np.unique(actual.reshape(-1,3),axis=0,return_inverse=True)
                        self.assertClosedGenus(points,indices.reshape(-1,3),2)
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),244.5585,delta=2.e-5)
        self.assertEqual(encode_body(source),before)

    def test_native_preview_rejects_bad_bound_then_accepts_notch_with_bores(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Notch and bores',),part=tube())
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(5.)
        for bound,expected in ((3.,False),(10.1,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            deadline = time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),expected)
