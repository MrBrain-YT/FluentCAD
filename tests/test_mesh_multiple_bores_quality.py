"""Conforming native right-prism export with bounded separate polygonal bores."""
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
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_prism_native_cap import _prove_candidate, _review_native_loop_clearance
from UI.model.mesh_prism_quality import _cap_triangulation, _grid, _grid_counts, _review_prism, ring_prism_quality_grid
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


HOLES = (
    np.asarray(((-4.,-1.6),(-1.5,-1.7),(-1.6,1.35),(-3.9,1.6))),
    np.asarray(((1.55,-1.45),(3.8,-1.35),(4.1,1.45),(1.6,1.75))),
)
THIRD = np.asarray(((-.6,2.4),(.85,2.7),(-.15,3.9)))
FALLBACK_HOLES = (
    np.asarray(((-4.4,-2.262),(-1.624,-1.49),(-1.032,1.405),(-4.176,1.208))),
    np.asarray(((1.924,-.633),(3.936,-1.967),(3.621,2.25),(1.701,.884))),
)


def tube(*, holes=HOLES, direction=(0.,0.,3.8)):
    return cad.Solid.extrude(cad.Face(wire(OUTER),[wire(hole[::-1]) for hole in holes]),direction)


class MeshMultipleBoresQualityTest(TestCase):
    def assertClosedGenus(self, points, triangles, holes):
        counts = incidence(triangles)
        self.assertTrue(all(c==counts[b,a]==1 for (a,b),c in counts.items()))
        self.assertEqual(len(points)-len(counts)//2+len(triangles),2-2*holes)
        self.assertEqual(len(points),len(np.unique(points,axis=0)))

    def test_exact_native_cap_keeps_three_or_four_oriented_cycles_in_both_poses(self):
        for holes in (HOLES, (*HOLES,THIRD)):
            part = tube(holes=holes)
            for pose in (cad.Location(),cad.Pos(-12.,5.,4.)*cad.Rot(23.,31.,-42.)):
                with self.subTest(holes=len(holes),pose=pose):
                    source = part.moved(pose)
                    snapshot = encode_body(source)
                    with self.assertRaises(UnsupportedRectangularMesh):
                        _review_prism(source,ring=True,unequal=True)
                    prism = _review_prism(source,multiple=True)
                    self.assertEqual(prism.ring_size,6)
                    self.assertEqual(sorted(prism.hole_sizes),sorted(map(len,holes)))
                    n = 6+sum(map(len,holes))
                    self.assertEqual(len(prism.base),n)
                    self.assertEqual(len(prism.native_cap),n+2*(len(holes)-1))
                    cap = _cap_triangulation(prism,12.)
                    edges = incidence(cap[1])
                    expected = {(i,(i+1)%6) for i in range(6)}
                    j = 6
                    for size in prism.hole_sizes:
                        expected |= {(j+i,j+(i-1)%size) for i in range(size)}
                        j += size
                    self.assertEqual({(a,b) for a,b in edges if (b,a) not in edges},expected)
                    points,facets = ring_prism_quality_grid(source,'3mf',3.,12.,2500,.04,math.radians(8.))
                    self.assertClosedGenus(points,facets,len(holes))
                    self.assertAlmostEqual(signed_volume(points[facets]-points[0]),source.volume,places=5)
                    for point in points[facets].mean(axis=1):
                        self.assertLess(source.distance_to(cad.Vertex(*point)),1.e-7)
                    self.assertEqual(encode_body(source),snapshot)

    def test_top_and_bottom_hole_order_do_not_affect_wall_owners_and_budget(self):
        source = tube(holes=HOLES[::-1])
        reverse = tube()
        a,b = (_review_prism(part,multiple=True) for part in (source,reverse))
        np.testing.assert_allclose(a.base,b.base,atol=1.e-9)
        self.assertEqual(a.hole_sizes,b.hole_sizes)
        self.assertEqual(a.native_cap,b.native_cap)
        cap = _cap_triangulation(a,5.55)
        n,k = _grid_counts(a,3.,5.55,848,cap)
        self.assertEqual((n,k),(4,3))
        pts,faces,owners = _grid(a,n,k,cap[1])
        self.assertClosedGenus(pts,faces,2)
        self.assertEqual(tuple(np.bincount(owners)),(256,256,*((24,)*14)))
        self.assertAlmostEqual(signed_volume(pts[faces]),335.7585,places=7)

    def test_invalid_multi_bore_clearance_and_wrong_facet_count_fail_closed(self):
        source = tube()
        prism = _review_prism(source,multiple=True)
        axis = prism.rise / prism.height
        overlapping = prism.base.copy()
        overlapping[10:14] = overlapping[6:10]
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'overlap|touch'):
            _review_native_loop_clearance(overlapping,6,axis,1.e-8,(4,4))
        external = prism.base.copy()
        external[10:] += (12.,0.,0.)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'strictly within'):
            _review_native_loop_clearance(external,6,axis,1.e-8,(4,4))
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'connectivity'):
            _prove_candidate(prism.base,6,axis,1.e-8,np.asarray(prism.native_cap[:-2]),hole_sizes=(4,4))
        flipped = np.asarray(prism.native_cap)[:,::-1]
        self.assertEqual(_prove_candidate(prism.base,6,axis,1.e-8,flipped,hole_sizes=(4,4)),prism.native_cap)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'budget'):
            ring_prism_quality_grid(source,'3mf',3.,5.55,847,.05,math.radians(8.))
        skewed = tube(direction=(.35,.2,3.8))
        with self.assertRaises(UnsupportedRectangularMesh):
            _review_prism(skewed,multiple=True)

    def test_mesh_export_uses_verified_multi_bore_fallback_and_reuses_consistent_preview(self):
        source = tube(holes=FALLBACK_HOLES)
        snapshot = encode_body(source)
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    options = dict(format_name=fmt,max_edge_length=5.,max_aspect_ratio=4.88)
                    with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                               wraps=ring_prism_quality_grid) as witness:
                        review = prepare_mesh(source,(0,),include_preview=True,**options)
                    witness.assert_called_once()
                    self.assertEqual(review.triangle_count,456)
                    self.assertEqual(review.source_face_count,16)
                    mesh, = review.preview
                    self.assertClosedGenus(mesh.points,mesh.facets,2)
                    path, = save_mesh(source,Path(loc,fmt),(0,),prepared=review,**options)
                    if fmt=='3mf':
                        _,points,triangles=read_3mf(path)[0]
                        self.assertClosedGenus(points,triangles,2)
                        actual=points[triangles]
                    else:
                        actual=read_stl(path,fmt=='stl-ascii')
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    edges,aspect=edge_and_aspect(actual)
                    self.assertLess(float(edges.max()),5.)
                    self.assertLess(float(aspect.max()),4.88)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),source.volume,delta=2.e-5)
        self.assertEqual(encode_body(source),snapshot)

    def test_native_preview_rejects_bad_aspect_then_preserves_the_two_holes(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog=MeshExportDialog(('Two through bores',),part=tube(holes=FALLBACK_HOLES))
        self.addCleanup(dialog.close)
        dialog.show()
        save=dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(5.)
        for bound,wanted in ((2.,False),(4.88,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout=time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),wanted)
