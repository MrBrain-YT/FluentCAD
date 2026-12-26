"""Constrained native mesh of a verified polygonal bore without concurrent spokes."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from test_mesh_convex_prism_quality import incidence
from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from test_mesh_polygon_ring_quality import OUTER, wire
from test_mesh_radial_ring_quality import INNER
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_export_quality import _measure
from UI.model.mesh_prism_quality import _cap_triangulation, _review_prism, ring_prism_quality_grid
from UI.model.mesh_prism_ring import _direct_panel_match, _homothetic_match, _panels_do_not_overlap, _radial_match
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


SHIFTED = INNER.copy()
SHIFTED[1] += (.13,.09)
LIMIT = 4.46


def tube():
    return cad.Solid.extrude(cad.Face(wire(OUTER), [wire(SHIFTED[::-1])]), (0.,0.,3.8))


class MeshDirectRingQualityTest(TestCase):
    def assertBore(self, points, triangles):
        edges = incidence(triangles)
        self.assertTrue(all(c == edges[b,a] == 1 for (a,b),c in edges.items()))
        self.assertEqual(len(points) - len(edges)//2 + len(triangles),0)
        self.assertEqual(len(np.unique(points,axis=0)),len(points))

    def test_direct_spokes_recover_unique_wire_pairing_for_every_start_vertex_without_center(self):
        normal = np.asarray([0.,0.,1.])
        out = np.column_stack((OUTER,np.zeros(len(OUTER))))
        hole = np.column_stack((SHIFTED,np.zeros(len(SHIFTED))))
        self.assertIsNone(_homothetic_match(out,hole,normal,1.e-8))
        self.assertIsNone(_radial_match(out,hole,normal,1.e-8))
        for i in range(len(OUTER)):
            outer = np.roll(out,i,axis=0)
            expected = np.roll(hole,i,axis=0)
            for k in range(len(OUTER)):
                with self.subTest(outer=i,inner=k):
                    inner = np.roll(hole,-k,axis=0)
                    np.testing.assert_array_equal(_direct_panel_match(outer,inner,normal,1.e-8),expected)

    def test_explicit_panel_separation_accepts_shared_full_edge_but_rejects_overlap_and_tangency(self):
        rect = np.asarray([(0.,0.),(2.,0.),(2.,2.),(0.,2.)])
        self.assertTrue(_panels_do_not_overlap([rect,rect+(2.,0.)],1.e-8))
        self.assertTrue(_panels_do_not_overlap([rect,rect+(2.1,0.)],1.e-8))
        self.assertFalse(_panels_do_not_overlap([rect,rect+(1.99,0.)],1.e-8))
        self.assertFalse(_panels_do_not_overlap([rect,rect+(2.,2.)],1.e-8))
        self.assertFalse(_panels_do_not_overlap([rect,rect+(2.,1.)],1.e-8))
        self.assertFalse(_panels_do_not_overlap([rect,rect+(1.e-9,1.e-9)],1.e-8))
        for x in (4.,4.999999999):
            outer = np.asarray([(-5.,-5.,0.),(5.,-5.,0.),(5.,5.,0.),(-5.,5.,0.)])
            inner = np.asarray([(x,-1.,0.),(x+1.,-1.,0.),(x+1.,1.,0.),(x,1.,0.)])
            with self.assertRaisesRegex(UnsupportedRectangularMesh,'strictly contained'):
                _direct_panel_match(outer,inner,np.asarray([0.,0.,1.]),1.e-8)

    def test_exact_native_bore_in_two_poses_keeps_oriented_area_and_volume(self):
        model = tube()
        for pose in (cad.Location(),cad.Pos(-12.,5.,4.)*cad.Rot(23.,31.,-42.)):
            with self.subTest(placement=pose):
                native = model.moved(pose)
                reviewed = _review_prism(native,ring=True)
                self.assertEqual(reviewed.ring_size,6)
                _, cap = _cap_triangulation(reviewed,LIMIT)
                self.assertEqual(len(cap),12)
                projected = reviewed.base[np.asarray(cap)]
                u,v,w = projected.transpose(1,0,2)
                areas = np.cross(v-u,w-u)@(reviewed.rise/reviewed.height)
                self.assertTrue(np.all(areas > 0.))
                self.assertAlmostEqual(float(areas.sum()*reviewed.height/2.),317.0623594,places=7)
                points, facets = ring_prism_quality_grid(native,'3mf',3.,LIMIT,720,.04,math.radians(8.))
                self.assertBore(points,facets)
                self.assertEqual(len(facets),672)
                edge,aspect = _measure(points,facets)
                self.assertLess(float(edge.max()),3.)
                self.assertLess(float(aspect.max()),LIMIT)
                self.assertAlmostEqual(signed_volume(points[facets]-points[0]),native.volume,places=5)
                for center in points[facets].mean(axis=1):
                    self.assertLess(native.distance_to(cad.Vertex(*center)),1.e-7)

    def test_verified_fallback_has_identical_preview_and_saved_stl_and_3mf(self):
        part = tube()
        encoded = encode_body(part)
        with TemporaryDirectory() as folder:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    options = dict(format_name=fmt,max_edge_length=5.,max_aspect_ratio=LIMIT)
                    with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                               wraps=ring_prism_quality_grid) as witness:
                        review = prepare_mesh(part,(0,),include_preview=True,**options)
                    witness.assert_called_once()
                    mesh, = review.preview
                    self.assertEqual(review.triangle_count,360)
                    self.assertEqual(review.source_face_count,14)
                    self.assertBore(mesh.points,mesh.facets)
                    target, = save_mesh(part,Path(folder,fmt),(0,),prepared=review,**options)
                    if fmt=='3mf':
                        _,pts,facets = read_3mf(target)[0]
                        self.assertBore(pts,facets)
                        actual = pts[facets]
                    else:
                        actual = read_stl(target,fmt=='stl-ascii')
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    size,aspect = edge_and_aspect(actual)
                    self.assertLess(float(size.max()),5.)
                    self.assertLess(float(aspect.max()),LIMIT)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),part.volume,delta=2.e-5)
        self.assertEqual(encode_body(part),encoded)

    def test_native_preview_rejects_impossible_aspect_then_shows_the_direct_bore(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Offset bore',),part=tube())
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(5.)
        for bound,wanted in ((2.,False),(LIMIT,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout = time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),wanted)
