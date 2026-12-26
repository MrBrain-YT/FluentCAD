"""Refine a straight right-prism bore whose wall thickness varies by ray."""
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
from UI.model.mesh_prism_quality import _cap_triangulation, _grid, _grid_counts, _review_prism, ring_prism_quality_grid
from UI.model.mesh_prism_ring import _homothetic_match, _radial_match
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


CENTER = np.asarray([.17, .45])
SCALES = np.asarray([.34, .51, .42, .47, .39, .53])
INNER = CENTER + SCALES[:, None] * (OUTER - CENTER)


def tube(*, hole=INNER, direction=(0., 0., 3.8)):
    return cad.Solid.extrude(cad.Face(wire(OUTER), [wire(hole[::-1])]), direction)


class MeshRadialRingQualityTest(TestCase):
    def assertAnnular(self, points, triangles):
        edges = incidence(triangles)
        self.assertTrue(all(count == edges[b,a] == 1 for (a,b), count in edges.items()))
        self.assertEqual(len(points) - len(edges)//2 + len(triangles), 0)
        self.assertEqual(len(np.unique(points, axis=0)), len(points))

    def test_native_wire_permutation_cannot_change_exact_radial_pairing_or_panel_area(self):
        outer = np.column_stack((OUTER, np.zeros(len(OUTER))))
        inner = np.column_stack((INNER, np.zeros(len(INNER))))
        normal = np.asarray([0.,0.,1.])
        for shift in range(len(outer)):
            a = np.roll(outer, shift, axis=0)
            b = np.roll(inner, -shift+1, axis=0)
            self.assertIsNone(_homothetic_match(a,b,normal,1.e-8))
            np.testing.assert_array_equal(_radial_match(a,b,normal,1.e-8), np.roll(inner,shift,axis=0))
        source = tube()
        self.assertTrue(source.is_valid)
        prism = _review_prism(source, ring=True)
        self.assertEqual(prism.ring_size,6)
        longest,triangles = _cap_triangulation(prism,5.)
        self.assertAlmostEqual(longest,10.,places=8)
        self.assertEqual(len(triangles),12)
        i,j,k = prism.base[np.asarray(triangles)].transpose(1,0,2)
        areas = np.cross(j-i,k-i)@(prism.rise/prism.height)
        self.assertTrue(np.all(areas > 0.))
        self.assertAlmostEqual(float(areas.sum()*prism.height/2.),source.volume,places=8)
        outlines = {(a,b) for a,b in incidence(triangles) if (b,a) not in incidence(triangles)}
        self.assertEqual(outlines,{(a,(a+1)%6) for a in range(6)} |
                         {(a+6,(a-1)%6+6) for a in range(6)})

    def test_varying_walls_stitch_to_caps_and_keep_volume_in_two_placements(self):
        basis = tube()
        for pose in (cad.Location(),cad.Pos(-12.,5.,4.)*cad.Rot(23.,31.,-42.)):
            with self.subTest(pose=pose):
                stock = basis.moved(pose)
                points, facets = ring_prism_quality_grid(stock,'3mf',3.,5.,800,.04,math.radians(8.))
                self.assertAnnular(points,facets)
                self.assertEqual(len(facets),672)
                lengths,aspects = _measure(points,facets)
                self.assertLess(float(lengths.max()),3.)
                self.assertLess(float(aspects.max()),5.)
                self.assertAlmostEqual(signed_volume(points[facets] - points[0]),316.598273,places=5)
                for center in points[facets].mean(axis=1):
                    self.assertLess(stock.distance_to(cad.Vertex(*center)),1.e-7)
        prism = _review_prism(basis, ring=True)
        cap = _cap_triangulation(prism,5.)
        n,k = _grid_counts(prism,3.,5.,672,cap)
        points, facets, owners = _grid(prism,n,k,cap[1])
        self.assertEqual((n,k),(4,3))
        self.assertEqual(tuple(np.bincount(owners)),(192,192,*((24,)*12)))
        self.assertAnnular(points,facets)

    def test_small_tangential_offset_cannot_be_certified_as_a_common_center(self):
        flat_outer = np.column_stack((OUTER, np.zeros(len(OUTER))))
        for delta in (.025, .000025):
            with self.subTest(delta=delta):
                shifted = INNER.copy()
                ray = OUTER[1]-CENTER
                ortho = np.asarray([-ray[1],ray[0]]) / np.linalg.norm(ray)
                shifted[1] += delta*ortho
                flat_inner = np.column_stack((shifted, np.zeros(len(INNER))))
                self.assertIsNone(_radial_match(flat_outer,flat_inner,np.asarray([0.,0.,1.]),1.e-8))
        skewed = tube(direction=(.35,.2,3.8))
        with self.assertRaises(UnsupportedRectangularMesh):
            _review_prism(skewed,ring=True)

    def test_impossible_quality_budget_does_not_produce_a_partial_or_overwritten_file(self):
        stock = tube()
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'budget'):
            ring_prism_quality_grid(stock,'3mf',3.,5.,671,.04,math.radians(8.))
        with TemporaryDirectory() as loc:
            target = Path(loc,'protected.3mf')
            target.write_bytes(b'current mesh')
            with self.assertRaisesRegex(ValueError,'Aspect ratio limit exceeded'):
                save_mesh(stock,target,(0,),format_name='3mf',max_edge_length=3.,max_aspect_ratio=2.)
            self.assertEqual(target.read_bytes(),b'current mesh')
            self.assertEqual(list(Path(loc).iterdir()),[target])

    def test_exact_fallback_is_used_by_preview_and_saved_stl_and_3mf(self):
        part = tube()
        encoded = encode_body(part)
        with TemporaryDirectory() as folder:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    options = dict(format_name=fmt,max_edge_length=5.,max_aspect_ratio=4.65)
                    with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                               wraps=ring_prism_quality_grid) as witness:
                        review = prepare_mesh(part,(0,),include_preview=True,**options)
                    witness.assert_called_once()
                    mesh, = review.preview
                    self.assertEqual(review.triangle_count,360)
                    self.assertEqual(review.source_face_count,14)
                    self.assertAnnular(mesh.points,mesh.facets)
                    target, = save_mesh(part,Path(folder,fmt),(0,),prepared=review,**options)
                    if fmt=='3mf':
                        _,pts,facets = read_3mf(target)[0]
                        self.assertAnnular(pts,facets)
                        actual = pts[facets]
                    else:
                        actual = read_stl(target,fmt=='stl-ascii')
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    size,aspect = edge_and_aspect(actual)
                    self.assertLess(float(size.max()),5.)
                    self.assertLess(float(aspect.max()),4.65)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),part.volume,delta=2.e-5)
        self.assertEqual(encode_body(part),encoded)

    def test_native_preview_rejects_unsatisfied_quality_then_shows_the_varying_bore(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Radial bore',),part=tube())
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(5.)
        for bound,wanted in ((2.,False),(4.65,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout = time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),wanted)
