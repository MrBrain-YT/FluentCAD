"""Exact cubic Coons patch with native solid edge references and projection proof."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_BezierCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.form_shared_box import (
    shared_box_arguments,transform_shared_box_cage,insert_shared_volume_knot,
)
from UI.model.form_box import FORM_BOX_KIND
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.spatial_coons_patch import COONS_SPATIAL_BOUNDARY,COONS_PATCH_ARCHIVE,coons_spatial_patch
from UI.model.surface_body import BOUNDARY_PATCH_KIND,boundary_patch_references
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version
from test_planar_patch_surface import _brep


def edge(poles):
    array=TColgp_Array1OfPnt(1,len(poles))
    for i,point in enumerate(poles,1):array.SetValue(i,gp_Pnt(*point))
    return cad.Edge(BRepBuilderAPI_MakeEdge(Geom_BezierCurve(array)).Edge())


def boundary_wire(amount=.6):
    a,b,c,d=(0.,0.,0.),(10.,0.,0.),(10.,8.,.5),(0.,8.,0.)
    return cad.Wire([edge((a,(10./3.,0.,amount),(20./3.,0.,-.2),b)),
                     cad.Edge.make_line(b,c),
                     edge((c,(20./3.,8.,.15),(10./3.,8.,.2),d)),
                     cad.Edge.make_line(d,a)])


def fixture():
    args=shared_box_arguments(size=(20.,25.,30.))
    args=transform_shared_box_cage(args,5,0,1,'vertex',translation=(.1,.1,.25),
                                  rotation_axis='z',degrees=0.,factor=1.)
    args=insert_shared_volume_knot(args,0,.37)
    source=Feature.create('Shaped Form',FORM_BOX_KIND,args)
    graph=FeatureGraph([source])
    body=graph.latest_solid
    cap=max(body.faces(),key=lambda f:f.center().Z)
    edges=list(body.edges())
    indices=[i for i,edge in enumerate(edges) if any(edge.is_same(candidate) for candidate in cap.edges())]
    if len(indices)!=4:
        raise AssertionError('Expected four topological edges of the shared Form cap.')
    return graph,source,indices


class SpatialCoonsModelTest(unittest.TestCase):
    def assert_loci(self,source,face):
        self.assertTrue(face.is_valid)
        self.assertEqual(face.geom_type,cad.GeomType.BSPLINE)
        self.assertFalse(face.inner_wires())
        self.assertEqual(len(face.edges()),4)
        for edge in source:
            matches=[candidate for candidate in face.edges()
                     if all(cad.Vertex(*edge.position_at(t)).distance_to(candidate)<=1.e-7
                            for t in (0.,.11,.29,.43,.67,.91,1.))]
            self.assertEqual(len(matches),1)
            self.assertAlmostEqual(matches[0].length,edge.length,places=6)

    def test_exact_line_and_cubic_Bezier_boundaries_native_projection(self):
        wire=boundary_wire()
        source=list(wire.edges())
        before=_brep(wire)
        patch=coons_spatial_patch(source).face
        self.assert_loci(source,patch)
        self.assertEqual(_brep(wire),before)
        support=BRep_Tool.Surface_s(patch.wrapped)
        self.assertEqual((support.UDegree(),support.VDegree()),(3,3))
        for u in (.11,.29,.5,.71,.89):
            for v in (.11,.29,.5,.71,.89):
                p=gp_Pnt();du=gp_Vec();dv=gp_Vec()
                support.D1(u,v,p,du,dv)
                self.assertGreater(abs(du.Crossed(dv).Z()),1.)
        reverse=coons_spatial_patch([edge.reversed() for edge in source[::-1]]).face
        self.assert_loci(source,reverse)
        self.assertAlmostEqual(reverse.area,patch.area,places=6)

    def test_exact_native_BSpline_solid_edges_and_associative_rebuild(self):
        graph,source,indices=fixture()
        source_id,refs=boundary_patch_references(graph,indices)
        operation=Feature.create('Spatial Coons',BOUNDARY_PATCH_KIND,
                                  {'edges':refs,COONS_SPATIAL_BOUNDARY:True},source_id)
        before=_brep(graph.latest_solid)
        result=graph.inserting(len(graph.features),[operation])
        self.assert_loci([list(graph.latest_solid.edges())[i] for i in indices],result.results[operation.id].face)
        self.assertIs(result.latest_solid,graph.latest_solid)
        self.assertEqual(_brep(result.latest_solid),before)
        # Rebuild a rigidly translated source via its reference origin; the
        # body-local refs and complete boundary should follow when unique.
        args={**source.parameters,'origin':[1.,2.,3.]}
        moved=result.replacing(replace(source,parameters=args))
        self.assertIn(operation.id,moved.results)
        old=result.results[operation.id].face.center()
        new=moved.results[operation.id].face.center()
        np.testing.assert_allclose(tuple(new-old),(1.,2.,3.),atol=1.e-6)
        with tempfile.TemporaryDirectory() as loc:
            path=Path(loc,'coons.fcad')
            save_snapshot(path,moved.latest_solid,[],[],feature_graph=moved)
            self.assertEqual(archive_version(path),COONS_PATCH_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),moved.to_data())
            self.assertAlmostEqual(loaded.results[operation.id].face.area,moved.results[operation.id].face.area,places=5)

    def test_projection_warnings_and_disconnected_edges_reject_without_repair(self):
        a,b,c,d=(0.,0.,0.),(10.,0.,0.),(10.,8.,.5),(0.,8.,0.)
        # This native boundary projects past the opposite edge. The
        # algebraic derivative bound rejects it rather than accepting a fold.
        wild=edge((a,(3.,12.,.1),(7.,12.,.2),b))
        wire=cad.Wire([wild,cad.Edge.make_line(b,c),cad.Edge.make_line(c,d),cad.Edge.make_line(d,a)])
        before=_brep(wire)
        with self.assertRaisesRegex(ValueError,'fold-free'):
            coons_spatial_patch(list(wire.edges()))
        self.assertEqual(_brep(wire),before)
        valid=list(boundary_wire().edges())
        with self.assertRaisesRegex(ValueError,'exactly four'):
            coons_spatial_patch(valid[:3])
        with self.assertRaisesRegex(ValueError,'open end or branch|distinct|connected loop'):
            coons_spatial_patch([*valid[:3],valid[0]])


class SpatialCoonsCommandTest(unittest.TestCase):
    def test_actual_solid_edge_command_creates_native_patch_and_undo(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,source,indices=fixture()
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_edge_indices=set(indices)
        self.assertTrue(owner.open_spatial_boundary_patch(),owner.report_status.call_args_list)
        created=manager.parametric_graph.features[-1]
        self.assertTrue(created.parameters[COONS_SPATIAL_BOUNDARY])
        self.assertEqual(created.input_id,source.id)
        self.assertTrue(manager.parametric_graph.results[created.id].face.is_valid)
        self.assertIs(manager.current_part,graph.latest_solid)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(created.id,manager.parametric_graph.results)
