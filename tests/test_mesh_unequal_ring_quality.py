"""Refine a straight right-prism bore whose two native loops have unequal arity."""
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
from UI.model.mesh_export_quality import _measure
from UI.model.mesh_prism_native_cap import _index_candidate, _prove_candidate
from UI.model.mesh_prism_quality import _cap_triangulation, _grid, _grid_counts, _review_prism, ring_prism_quality_grid
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


INNER = np.asarray(((-2.2,-1.7),(1.6,-1.4),(2.1,1.3),(-1.6,1.9)))


def tube(*, hole=INNER, direction=(0.,0.,3.8)):
    return cad.Solid.extrude(cad.Face(wire(OUTER),[wire(hole[::-1])]),direction)


class MeshUnequalRingQualityTest(TestCase):
    def assertClosedAnnulus(self, points, triangles):
        incidence_map = incidence(triangles)
        self.assertTrue(all(n == incidence_map[b,a] == 1 for (a,b),n in incidence_map.items()))
        self.assertEqual(len(points) - len(incidence_map)//2 + len(triangles),0)
        self.assertEqual(len(np.unique(points,axis=0)),len(points))

    def test_isolated_native_cap_preserves_actual_unequal_wires_and_exact_faces_in_two_poses(self):
        for location in (cad.Location(),cad.Pos(4.,-7.,2.)*cad.Rot(23.,31.,-42.)):
            part = tube().moved(location)
            untouched = encode_body(part)
            with self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(part,ring=True)
            data = _review_prism(part,ring=True,unequal=True)
            self.assertEqual(data.ring_size,6)
            self.assertEqual(len(data.base),10)
            self.assertEqual(len(data.native_cap),10)
            self.assertAlmostEqual(data.double_area,182.21,places=8)
            outline = {(i,(i+1)%6) for i in range(6)} | {(i+6,(i-1)%4+6) for i in range(4)}
            edges = incidence(data.native_cap)
            self.assertEqual({(a,b) for a,b in edges if (b,a) not in edges},outline)
            pts, tris = ring_prism_quality_grid(part,'3mf',3.,5.4,650,.04,math.radians(8.))
            self.assertClosedAnnulus(pts,tris)
            self.assertEqual(len(tris),560)
            self.assertAlmostEqual(signed_volume(pts[tris]-pts[0]),346.199,places=6)
            lengths,aspects = _measure(pts,tris)
            self.assertLess(float(lengths.max()),3.)
            self.assertLess(float(aspects.max()),5.4)
            for point in pts[tris].mean(axis=1):
                self.assertLess(part.distance_to(cad.Vertex(*point)),1.e-7)
            self.assertEqual(encode_body(part),untouched)

    def test_cap_nodes_that_drift_or_repeat_and_crossing_triangles_fail_review(self):
        stock = tube()
        data = _review_prism(stock,ring=True,unequal=True)
        base = data.base
        tolerance = 1.e-8
        self.assertEqual(tuple(_index_candidate(base[::-1],base,tolerance)),tuple(reversed(range(10))))
        extra = np.concatenate((base,base[:1]))
        repeat = np.concatenate((base[:-1],base[:1]))
        drift = base.copy()
        drift[0] += (.00025,0.,0.)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'added or lost'):
            _index_candidate(extra,base,tolerance)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'same corner'):
            _index_candidate(repeat,base,tolerance)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'no unique'):
            _index_candidate(drift,base,tolerance)
        axis = data.rise/data.height
        swapped = np.asarray(data.native_cap)
        swapped = swapped[:,::-1]
        self.assertEqual(_prove_candidate(base,6,axis,tolerance,swapped),data.native_cap)
        bad = np.asarray(data.native_cap)
        bad[0] = bad[1]
        bad[0,0] = bad[0,1]
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'connectivity'):
            _prove_candidate(base,6,axis,tolerance,bad)

    def test_rim_uses_different_side_counts_around_each_loop_with_one_conforming_lattice(self):
        prism = _review_prism(tube(),ring=True,unequal=True)
        cap = _cap_triangulation(prism,5.4)
        n,k = _grid_counts(prism,3.,5.4,560,cap)
        self.assertEqual((n,k),(4,3))
        pts,faces,owners = _grid(prism,n,k,cap[1])
        self.assertClosedAnnulus(pts,faces)
        self.assertEqual(tuple(np.bincount(owners)),(160,160,*((24,)*10)))
        for i in range(6,10):
            corner = prism.base[i]
            target = corner + prism.rise/k
            key, = np.flatnonzero(np.linalg.norm(pts-target,axis=1) < 1.e-9)
            found = set(owners[np.any(faces==key,axis=1)])
            self.assertEqual(len(found),2)
            self.assertTrue(found <= set(range(8,12)))

    def test_bounded_quality_budgets_and_unsupported_multiple_or_skewed_bores(self):
        solid = tube()
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'aspect'):
            ring_prism_quality_grid(solid,'3mf',3.,2.8,620,.04,math.radians(8.))
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'budget'):
            ring_prism_quality_grid(solid,'3mf',3.,5.4,559,.04,math.radians(8.))
        extra_hole = np.asarray([(3.2,-.4),(4.1,-.4),(4.1,.5),(3.2,.5)])
        twice = cad.Solid.extrude(cad.Face(wire(OUTER),[wire(INNER[::-1]),wire(extra_hole[::-1])]),(0,0,3.8))
        for bad in (twice,tube(direction=(.35,.2,3.8))):
            self.assertTrue(bad.is_valid)
            with self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(bad,ring=True,unequal=True)
        with TemporaryDirectory() as loc:
            target = Path(loc,'protected.3mf')
            target.write_bytes(b'current mesh')
            with self.assertRaisesRegex(ValueError,'Aspect ratio limit exceeded'):
                save_mesh(solid,target,(0,),format_name='3mf',max_edge_length=3.,max_aspect_ratio=2.)
            self.assertEqual(target.read_bytes(),b'current mesh')

    def test_exact_fallback_is_reused_by_preview_and_each_saved_file(self):
        hole = np.asarray(((-3.5,-2.5),(2.,-2.1),(2.2,2.4),(-2.6,3.)))
        part = tube(hole=hole)
        untouched = encode_body(part)
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    options = dict(format_name=fmt,max_edge_length=3.,max_aspect_ratio=6.93)
                    with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                               wraps=ring_prism_quality_grid) as witness:
                        review = prepare_mesh(part,(0,),include_preview=True,**options)
                    witness.assert_called_once()
                    mesh, = review.preview
                    self.assertEqual(review.triangle_count,560)
                    self.assertEqual(review.source_face_count,12)
                    self.assertClosedAnnulus(mesh.points,mesh.facets)
                    target, = save_mesh(part,Path(loc,fmt),(0,),prepared=review,**options)
                    if fmt=='3mf':
                        _,pts,facets = read_3mf(target)[0]
                        self.assertClosedAnnulus(pts,facets)
                        actual = pts[facets]
                    else:
                        actual = read_stl(target,fmt=='stl-ascii')
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    size,aspect = edge_and_aspect(actual)
                    self.assertLess(float(size.max()),3.)
                    self.assertLess(float(aspect.max()),6.93)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),part.volume,delta=2.e-5)
        self.assertEqual(encode_body(part),untouched)

    def test_native_preview_rejects_bad_aspect_then_shows_unequal_ring(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        hole = np.asarray(((-3.5,-2.5),(2.,-2.1),(2.2,2.4),(-2.6,3.)))
        dialog = MeshExportDialog(('Unequal ring',),part=tube(hole=hole))
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(3.)
        for bound,wanted in ((2.,False),(6.93,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout = time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),wanted)
