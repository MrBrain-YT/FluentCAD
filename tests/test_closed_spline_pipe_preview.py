"""The preview samples the intact native chart instead of replacing its BREP."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from UI.model.ModelConverter import CAD_NODE,CAD_UV,CAD_SOURCE
from UI.model.closed_spline_pipe_preview import (UnsupportedClosedPreview,closed_face_chart,
    closed_face_grid,closed_spline_pipe_preview,_mesh_closed_faces)
from UI.model.sketch_pipe import build_pipe_on_edges
from test_closed_revolution_spline_pipe import design


class ClosedSplinePreviewTest(TestCase):
    @classmethod
    def setUpClass(cls):
        *_,axis,path=design()
        cls.tube=build_pipe_on_edges([axis.reversed()],size=.08,thickness=.012,
            native_spline_kind=cad.GeomType.BSPLINE,native_closed_spline=True)

    def test_exact_native_two_charts_and_unsampled_surface_points(self):
        for face in self.tube.faces():
            xyz,u,v=closed_face_grid(face,.003)
            self.assertLess(np.linalg.norm(xyz[0]-xyz[-1],axis=1).max(),1.e-5)
            self.assertLess(np.linalg.norm(xyz[:,0]-xyz[:,-1],axis=1).max(),1.e-5)
            native=BRepAdaptor_Surface(face.wrapped)
            rng=np.random.default_rng(42)
            for i,j in zip(rng.integers(0,len(u)-1,70),rng.integers(0,len(v)-1,70)):
                for a,b in ((.22,.67),(.83,.19),(.17,.18),(.79,.81)):
                    p=np.asarray(native.Value(u[i]*(1-a)+u[i+1]*a,v[j]*(1-b)+v[j+1]*b).Coord())
                    if a>=b:
                        approximate=xyz[i,j]*(1-a)+xyz[i+1,j]*(a-b)+xyz[i+1,j+1]*b
                    else:
                        approximate=xyz[i,j]*(1-b)+xyz[i+1,j+1]*a+xyz[i,j+1]*(b-a)
                    self.assertLess(np.linalg.norm(p-approximate),.0035)

    def test_actual_preview_two_faces_no_fake_node_provenance(self):
        volume=self.tube.volume
        with patch('UI.model.closed_spline_pipe_preview.b123d_to_pro_mesh',side_effect=AssertionError('unexpected fallback')):
            mesh=closed_spline_pipe_preview(self.tube)
        self.assertEqual(set(mesh.cell_data['face_id']),{0,1})
        self.assertLess(mesh.n_cells,50000)
        self.assertNotIn(CAD_NODE,mesh.point_data);self.assertNotIn(CAD_UV,mesh.point_data)
        self.assertNotIn(CAD_SOURCE,mesh.field_data)
        self.assertTrue(np.all(np.isfinite(mesh.cell_normals)))
        self.assertAlmostEqual(self.tube.volume,volume,places=10);self.assertTrue(self.tube.is_valid)

    def test_reject_other_geometry_and_fallback_to_ordinary_mesher(self):
        box=cad.Solid.make_box(2,3,4)
        with self.assertRaises(UnsupportedClosedPreview):closed_face_chart(box.faces()[0])
        with self.assertRaises(UnsupportedClosedPreview):_mesh_closed_faces(box,.003)
        with patch('UI.model.closed_spline_pipe_preview.b123d_to_pro_mesh',return_value='ordinary') as fallback:
            self.assertEqual(closed_spline_pipe_preview(box),'ordinary')
            fallback.assert_called_once_with(box,tol=.005,ang=.22)
        with self.assertRaises(UnsupportedClosedPreview):closed_face_grid(self.tube.faces()[0],0.)
        native=BRepAdaptor_Surface(self.tube.faces()[0].wrapped).BSpline()
        u0,u1,v0,v1=native.Bounds()
        cut=BRepBuilderAPI_MakeFace(native,u0,(u0+u1)/2,v0,v1,1.e-7)
        self.assertTrue(cut.IsDone())
        partial=cad.Face(cut.Face())
        with self.assertRaises(UnsupportedClosedPreview):closed_face_chart(partial)
