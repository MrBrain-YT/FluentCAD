"""Repair cap aspect with certified internal flips and unchanged native loops."""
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
from test_mesh_unequal_ring_quality import tube
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_export_quality import _measure
from UI.model.mesh_prism_native_cap import _interior_flips, improve_native_cap, native_cap_quality
from UI.model.mesh_prism_quality import _cap_triangulation, _review_prism, _verify_cap_partition, ring_prism_quality_grid
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


HOLE=np.asarray(((-3.5,-2.5),(2.,-2.1),(2.2,2.4),(-2.6,3.)))
LIMIT=6.7


def stock():
    return tube(hole=HOLE)


class NativeCapFlipQualityTest(TestCase):
    def assertClosedAnnulus(self, points, triangles):
        directed=incidence(triangles)
        self.assertTrue(all(c==directed[b,a]==1 for (a,b),c in directed.items()))
        self.assertEqual(len(points)-len(directed)//2+len(triangles),0)
        self.assertEqual(len(points),len(np.unique(points,axis=0)))

    def test_quality_repair_changes_one_internal_diagonal_and_no_border_or_vertex(self):
        for pose in (cad.Location(),cad.Pos(-4.,11.,2.)*cad.Rot(23.,-32.,38.)):
            part=stock().moved(pose)
            encoded=encode_body(part)
            data=_review_prism(part,ring=True,unequal=True)
            original=data.native_cap
            axis=data.rise/data.height
            _,before_aspect=_measure(data.base,np.asarray(original))
            self.assertGreater(float(before_aspect.max()),6.87)
            with self.assertRaisesRegex(UnsupportedRectangularMesh,'aspect'):
                native_cap_quality(data.base,original,axis,LIMIT)
            longest,changed=_cap_triangulation(data,LIMIT)
            self.assertEqual(_cap_triangulation(data,LIMIT),(longest,changed))
            self.assertAlmostEqual(longest,10.,places=8)
            self.assertNotEqual(changed,original)
            _,after_aspect=_measure(data.base,np.asarray(changed))
            self.assertAlmostEqual(float(after_aspect.max()),20./3.,places=7)
            prior=incidence(original)
            next_edges=incidence(changed)
            def border(edges):
                return {(a,b) for a,b in edges if (b,a) not in edges}
            self.assertEqual(border(prior),border(next_edges))
            lost=set(prior)-set(next_edges)
            gained=set(next_edges)-set(prior)
            self.assertEqual(len(lost),2)
            self.assertEqual(len(gained),2)
            self.assertFalse(lost & border(prior))
            self.assertEqual(set(np.asarray(changed).flat),set(range(len(data.base))))
            _verify_cap_partition(data,changed,axis)
            self.assertEqual(data.native_cap,original)
            self.assertEqual(encode_body(part),encoded)

    def test_repair_never_flips_a_single_border_edge_or_a_reflex_quad(self):
        # Triangle pair sharing the long horizontal diagonal; the other
        # diagonal leaves the reflex wedge.
        planar=np.asarray([(0.,0.),(4.,0.),(2.,2.),(.25,-1.)])
        self.assertEqual(list(_interior_flips(planar,((0,1,2),),1.e-8)),[])
        regular=np.asarray([(0.,0.),(4.,0.),(2.,2.),(2.,-1.)])
        self.assertEqual(len(list(_interior_flips(regular,((0,1,2),(1,0,3)),1.e-8))),1)
        reflex=np.asarray([(0.,0.),(4.,0.),(1.,2.),(-1.,-1.)])
        self.assertEqual(list(_interior_flips(reflex,((0,1,2),(1,0,3)),1.e-8)),[])
        shallow=np.asarray([(0.,0.),(4.,0.),(2.,2.),(3.e-10,-2.e-10)])
        self.assertEqual(list(_interior_flips(shallow,((0,1,2),(1,0,3)),1.e-8)),[])

    def test_existing_cap_is_reused_and_infeasible_local_repair_does_not_change_source(self):
        native=stock()
        data=_review_prism(native,ring=True,unequal=True)
        with patch('UI.model.mesh_prism_quality.improve_native_cap',
                   side_effect=AssertionError('already suitable cap was repaired')):
            self.assertEqual(_cap_triangulation(data,6.93)[1],data.native_cap)
        snapshot=encode_body(native)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'certified interior flips'):
            improve_native_cap(data.base,data.ring_size,data.native_cap,data.rise/data.height,1.e-8,6.6)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'budget'):
            ring_prism_quality_grid(native,'3mf',3.,LIMIT,559,.04,math.radians(8.))
        with TemporaryDirectory() as loc:
            target=Path(loc,'current.3mf')
            target.write_bytes(b'current mesh')
            with self.assertRaisesRegex(ValueError,'Aspect ratio limit exceeded'):
                save_mesh(native,target,(0,),format_name='3mf',max_edge_length=3.,max_aspect_ratio=2.)
            self.assertEqual(target.read_bytes(),b'current mesh')
        self.assertEqual(encode_body(native),snapshot)

    def test_repaired_cap_is_used_identically_by_preview_binary_ascii_and_3mf(self):
        part=stock()
        snapshot=encode_body(part)
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    options=dict(format_name=fmt,max_edge_length=3.,max_aspect_ratio=LIMIT)
                    with patch('UI.model.mesh_prism_quality.improve_native_cap', wraps=improve_native_cap) as repair:
                        preview=prepare_mesh(part,(0,),include_preview=True,**options)
                    repair.assert_called_once()
                    mesh,=preview.preview
                    self.assertClosedAnnulus(mesh.points,mesh.facets)
                    self.assertEqual(preview.triangle_count,560)
                    path,=save_mesh(part,Path(loc,fmt),(0,),prepared=preview,**options)
                    if fmt=='3mf':
                        _,points,facets=read_3mf(path)[0]
                        self.assertClosedAnnulus(points,facets)
                        actual=points[facets]
                    else:
                        actual=read_stl(path,fmt=='stl-ascii')
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    lengths,aspects=edge_and_aspect(actual)
                    self.assertLess(float(lengths.max()),3.)
                    self.assertLess(float(aspects.max()),LIMIT)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),part.volume,delta=2.e-5)
        self.assertEqual(encode_body(part),snapshot)

    def test_native_preview_rejects_stricter_bound_then_enables_repaired_cap(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog=MeshExportDialog(('Repaired internal diagonals',),part=stock())
        self.addCleanup(dialog.close)
        dialog.show()
        save=dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(3.)
        for bound,wanted in ((6.6,False),(LIMIT,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout=time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),wanted)
