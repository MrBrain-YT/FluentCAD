"""Conforming export retains genuine reflex walls and separately owned bores."""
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
from test_mesh_polygon_ring_quality import wire
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_prism_native_cap import _review_native_loop_clearance, _strict_loop_separation
from UI.model.mesh_prism_outline import _segments_touch
from UI.model.mesh_prism_quality import _review_prism, ring_prism_quality_grid
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


OUTER = np.asarray(((0.,0.),(16.,0.),(16.,11.),(0.,11.)))
INNER = np.asarray(((2.,2.),(7.,2.),(7.,4.),(4.,4.),(4.,8.),(2.,8.)))
OTHER = np.asarray(((9.,2.),(13.,2.3),(13.5,6.4),(9.,7.1)))
THIRD = np.asarray(((10.,8.),(13.,8.5),(10.,9.5)))
U = np.asarray(((1.,1.),(10.,1.),(10.,9.),(8.,9.),(8.,3.),(3.,3.),(3.,9.),(1.,9.)))
BAY = np.asarray(((4.,4.1),(7.,4.2),(7.2,6.1),(4.1,6.2)))


def tube(*, bores=(INNER, OTHER), direction=(0.,0.,4.2)):
    return cad.Solid.extrude(cad.Face(wire(OUTER),[wire(hole[::-1]) for hole in bores]),direction)


def as_chart(*loops):
    return np.column_stack((np.concatenate(loops), np.zeros(sum(map(len,loops)))))


class MeshReflexBoreQualityTest(TestCase):
    def assertClosedGenus(self, points, faces, holes):
        edges = incidence(faces)
        self.assertTrue(all(count == edges[b,a] == 1 for (a,b),count in edges.items()))
        self.assertEqual(len(points)-len(edges)//2+len(faces), 2-2*holes)
        self.assertEqual(len(points), len(np.unique(points,axis=0)))

    def test_exact_reflex_bore_remains_an_oriented_native_boundary_in_two_poses(self):
        for bores in ((INNER,OTHER), (THIRD,OTHER,INNER)):
            for pose in (cad.Location(),cad.Pos(-4.,7.,2.)*cad.Rot(-23.,31.,42.)):
                with self.subTest(holes=len(bores),pose=pose):
                    source = tube(bores=bores).moved(pose)
                    snapshot = encode_body(source)
                    with self.assertRaises(UnsupportedRectangularMesh):
                        _review_prism(source,multiple=True)
                    prism = _review_prism(source,multiple=True,concave_bores=True)
                    self.assertEqual(prism.ring_size,4)
                    self.assertEqual(sorted(prism.hole_sizes),sorted(map(len,bores)))
                    count = len(prism.base)
                    self.assertEqual(len(prism.native_cap), count+2*(len(bores)-1))
                    cap_edges = incidence(prism.native_cap)
                    expected = {(i,(i+1)%4) for i in range(4)}
                    offset = 4
                    for n in prism.hole_sizes:
                        expected |= {(offset+i,offset+(i-1)%n) for i in range(n)}
                        offset += n
                    self.assertEqual({(a,b) for a,b in cap_edges if (b,a) not in cap_edges},expected)
                    points,facets = ring_prism_quality_grid(source,'3mf',8.,28.,2500,.04,math.radians(8.))
                    self.assertClosedGenus(points,facets,len(bores))
                    self.assertAlmostEqual(signed_volume(points[facets]-points[0]),source.volume,places=5)
                    for center in points[facets].mean(axis=1):
                        self.assertLess(source.distance_to(cad.Vertex(*center)),1.e-6)
                    self.assertEqual(encode_body(source),snapshot)

    def test_concave_bay_allows_another_bore_without_a_separating_hull_axis(self):
        hull = U[[0,1,2,7]]
        self.assertFalse(_strict_loop_separation(hull,BAY,1.e-7))
        _review_native_loop_clearance(as_chart(OUTER,U,BAY),4,np.array((0.,0.,1.)),1.e-8,
                                      (8,4),concave_bores=True)
        source = tube(bores=(U,BAY))
        prism = _review_prism(source,multiple=True,concave_bores=True)
        self.assertEqual(sorted(prism.hole_sizes),[4,8])
        self.assertAlmostEqual(prism.double_area*prism.height/2.,source.volume,places=7)

    def test_bore_pair_clearance_fails_for_nesting_crossing_and_contact(self):
        nested = np.asarray(((1.4,4.2),(2.3,4.2),(2.3,6.1),(1.4,6.1)))
        crossing = BAY-np.array((2.3,0.))
        touching = BAY-np.array((1.,0.))
        axis = np.asarray((0.,0.,1.))
        for bad in (nested,crossing,touching):
            for holes in ((U,bad),(bad,U)):
                with self.subTest(holes=tuple(map(len,holes))):
                    base = as_chart(OUTER,*holes)
                    with self.assertRaisesRegex(UnsupportedRectangularMesh,'overlap, touch'):
                        _review_native_loop_clearance(base,4,axis,1.e-8,tuple(map(len,holes)),concave_bores=True)

    def test_reflex_route_does_not_accept_skewed_or_merely_convex_holes(self):
        simple = np.asarray(((2.,2.),(5.,2.),(5.,4.),(2.,4.)))
        for source in (tube(direction=(.35,.2,4.2)),tube(bores=(simple,OTHER))):
            before = encode_body(source)
            with self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(source,multiple=True,concave_bores=True)
            self.assertEqual(encode_body(source),before)

    def test_quantized_exact_route_and_preview_round_trip_all_three_formats(self):
        source = tube()
        before = encode_body(source)
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(fmt=fmt):
                    exact, faces = ring_prism_quality_grid(source,fmt,8.,24.,2500,.04,math.radians(8.))
                    self.assertClosedGenus(exact,faces,2)
                    edge,aspect = edge_and_aspect(exact[faces])
                    self.assertLessEqual(float(edge.max()),8.)
                    self.assertLessEqual(float(aspect.max()),24.)
                    options = dict(format_name=fmt,max_edge_length=8.,max_aspect_ratio=24.)
                    prep = prepare_mesh(source,(0,),include_preview=True,**options)
                    mesh, = prep.preview
                    path, = save_mesh(source,Path(loc,fmt),(0,),prepared=prep,**options)
                    if fmt=='3mf':
                        _,points,facets = read_3mf(path)[0]
                        actual = points[facets]
                    else:
                        actual = read_stl(path,fmt=='stl-ascii')
                        points, facets = np.unique(actual.reshape(-1,3),axis=0,return_inverse=True)
                        facets = facets.reshape(-1,3)
                    self.assertClosedGenus(points,facets,2)
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),581.28,delta=4.e-5)
        self.assertEqual(encode_body(source),before)

    def test_native_cap_edges_distinguish_extension_contact_and_proper_crossing(self):
        a,b,c,d = np.asarray(((2.,2.),(7.,2.),(7.,4.),(9.,2.)))
        self.assertFalse(_segments_touch(a,b,c,d,1.e-8))
        self.assertTrue(_segments_touch(a,b,c,b,1.e-8))
        q,r = np.asarray(((4.,2.-1.e-9),(6.,2.+1.e-9)))
        self.assertTrue(_segments_touch(a,b,q,r,1.e-8))
        x,y = np.asarray(((5.,1.),(4.,3.)))
        self.assertTrue(_segments_touch(a,b,x,y,1.e-8))

    def test_rotated_3mf_public_export_uses_exact_certified_reflex_fallback(self):
        pose = cad.Pos(-4.,7.,2.)*cad.Rot(-23.,31.,42.)
        source = tube().moved(pose)
        before = encode_body(source)
        options = dict(format_name='3mf',max_edge_length=8.,max_aspect_ratio=24.)
        with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                   wraps=ring_prism_quality_grid) as witness:
            prep = prepare_mesh(source,(0,),include_preview=True,**options)
        witness.assert_called_once()
        self.assertEqual(prep.triangle_count,372)
        mesh, = prep.preview
        with TemporaryDirectory() as loc:
            path, = save_mesh(source,Path(loc,'rotated'),(0,),prepared=prep,**options)
            _,points,facets = read_3mf(path)[0]
        self.assertClosedGenus(points,facets,2)
        np.testing.assert_array_equal(points[facets],mesh.points[mesh.facets])
        max_edge,aspect = edge_and_aspect(points[facets])
        self.assertLessEqual(float(max_edge.max()),8.)
        self.assertLessEqual(float(aspect.max()),24.)
        self.assertAlmostEqual(signed_volume(points[facets]-points[0]),source.volume,places=5)
        self.assertEqual(encode_body(source),before)

    def test_native_preview_rejects_bad_bound_then_accepts_reflex_bore(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Reflex bore',),part=tube())
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(8.)
        for bound,expected in ((4.,False),(24.,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            deadline = time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),expected)
