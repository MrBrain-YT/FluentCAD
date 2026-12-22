"""Directed native B-spline and Bézier isocurves in sketch and Split Face."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.split_face_dialog import SplitFaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_lines
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.spline_iso_vector import SPLINE_ISO_SPLIT,SPLINE_ISO_SPLIT_ARCHIVE,SPLINE_ISO_VECTOR_MODE,SPLINE_ISO_VECTOR_ARCHIVE,project_line_to_spline_iso
from UI.model.split_face_groups import review_split_face_groups
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from test_spline_range_split_body import patch
from test_round_face_modifications import _frozen,_brep
from test_zz_split_face_projected_edges import start_line,target_ref
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def line(a=(1.8,3.,5.),b=(4.2,3.,5.)):
    return cad.Edge.make_line(a,b)


def fixture(bspline=False):
    base=_frozen(cad.Solid.extrude(patch(bspline),(0.,0.,-3.)))
    plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,5.]})
    source=start_line(plane,[(1.8,3.),(4.2,3.)])
    graph=FeatureGraph([base,plane,source])
    kind=cad.GeomType.BSPLINE if bspline else cad.GeomType.BEZIER
    index=max((i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==kind),
              key=lambda i:graph.latest_solid.faces()[i].center().Z)
    args={'faces':[target_ref(graph,base,index)],'tools':[{'kind':'sketch','feature_id':source.id}],
          'split_projection':'vector','split_axis':{'kind':'world','axis':'Z'},'split_reverse_vector':True,
          EXACT_SPLIT_PROJECTION:True,SPLINE_ISO_SPLIT:True}
    return graph,base,plane,source,index,Feature.create('Native spline iso split','split_face',args,base.id)


class ExactSplineIsoVectorTest(unittest.TestCase):
    def test_native_curve_preserved_in_both_iso_directions_and_traversal(self):
        for bspline in (False,True):
            face=patch(bspline)
            before=_brep(face)
            surface=BRepAdaptor_Surface(face.wrapped,True)
            for u_fixed,reverse in ((False,False),(False,True),(True,False),(True,True)):
                with self.subTest(bspline=bspline,u_fixed=u_fixed,reverse=reverse):
                    points=((3.,1.8,5.),(3.,4.2,5.)) if u_fixed else ((1.8,3.,5.),(4.2,3.,5.))
                    if reverse:
                        points=points[::-1]
                    source=line(*points)
                    result=project_line_to_spline_iso(source,face,(0.,0.,-1.))
                    self.assertEqual(result.geom_type,face.geom_type)
                    for k,parameter in enumerate((.3,.7) if not reverse else (.7,.3)):
                        actual=result.position_at(float(k))
                        u,v=(.5,parameter) if u_fixed else (parameter,.5)
                        expect=cad.Vector(surface.Value(u,v).Coord())
                        self.assertLess((actual-expect).length,1.e-7)
                    self.assertGreater(result.length,source.length)
                    self.assertEqual(_brep(face),before)

    def test_actual_transformed_chart_and_first_forward_direction(self):
        pose=cad.Location((20.,-3.,6.),(22.,-41.,30.))
        matrix=pose.wrapped.Transformation().VectorialPart()
        direction=cad.Vector(*(-matrix.Value(i,3) for i in (1,2,3)))
        face=-patch().moved(pose)
        source=line().moved(pose)
        result=project_line_to_spline_iso(source,face,direction)
        expect=project_line_to_spline_iso(line(),patch(),(0.,0.,-1.)).moved(pose)
        for t in (0.,.5,1.):
            self.assertLess((result.position_at(t)-expect.position_at(t)).length,2.e-6)

    def test_refuses_non_affine_backward_and_outside_finite_range(self):
        face=patch()
        for source,direction,message in (
            (line(),(0,0,1),'first-forward'),
            (line((1.,3.,5.),(4.2,3.,5.)),(0,0,-1),'finite native spline trim'),
            (line(),(.2,0,-1),'not affine'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError,message):
                project_line_to_spline_iso(source,face,direction)

    def test_diagonal_native_polynomial_restriction_crosses_bspline_knot_grid(self):
        surface=BRep_Tool.Surface_s(patch(True).wrapped).Copy()
        surface.InsertUKnot(.4,1,1.e-10,True)
        surface.InsertVKnot(.6,1,1.e-10,True)
        multi=cad.Face(BRepBuilderAPI_MakeFace(surface,.3,.7,.3,.7,1.e-7).Face())
        for face in (patch(),patch(True),multi):
            for first,last in (((.3,.3),(.7,.7)),((.7,.3),(.3,.7)),((.3,.65),(.7,.35))):
                with self.subTest(kind=face.geom_type,first=first,last=last):
                    source=line((6.*first[0],6.*first[1],5.),(6.*last[0],6.*last[1],5.))
                    actual=project_line_to_spline_iso(source,face,(0.,0.,-1.))
                    adaptor=BRepAdaptor_Surface(face.wrapped,True)
                    for t in (0.,.11,.25,.5,.75,.9,1.):
                        uv=tuple(a+(b-a)*t for a,b in zip(first,last,strict=True))
                        expect=cad.Vector(adaptor.Value(*uv).Coord())
                        self.assertLess(actual.distance_to(cad.Vertex(*expect)),2.e-7)
                    self.assertLess((actual.position_at(0.)-cad.Vector(adaptor.Value(*first).Coord())).length,2.e-7)
                    self.assertLess((actual.position_at(1.)-cad.Vector(adaptor.Value(*last).Coord())).length,2.e-7)

    def test_diagonal_authored_sketch_creates_dividing_native_curve(self):
        graph,base,plane,source,index,step=fixture()
        graph.edit(source.id,parameters={**source.parameters,'points':{'0':[1.8,2.1],'1':[4.2,3.8]}})
        result,seams=review_split_face_groups(graph.latest_solid,base.id,graph.body_names[base.id],[step.parameters],graph.results,draft=True)
        self.assertEqual(len(result.faces()),len(graph.latest_solid.faces())+1)
        self.assertEqual(len(seams),1)
        self.assertAlmostEqual(result.volume,graph.latest_solid.volume)

    def test_native_solid_split_and_exact_archive_for_both_spline_types(self):
        for bspline in (False,True):
            graph,base,plane,source,index,step=fixture(bspline)
            original=graph.latest_solid
            result,seams=review_split_face_groups(original,base.id,graph.body_names[base.id],[step.parameters],graph.results,draft=True)
            self.assertEqual(len(result.faces()),len(original.faces())+1)
            self.assertEqual(len(seams),1)
            self.assertEqual(seams[0].geom_type,original.faces()[index].geom_type)
            self.assertAlmostEqual(result.volume,original.volume)
            built=graph.inserting(len(graph.features),[step])
            with TemporaryDirectory() as loc:
                path=Path(loc,'split.fcad')
                save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
                self.assertEqual(archive_version(path),SPLINE_ISO_SPLIT_ARCHIVE)
                loaded=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(loaded.feature_step(step.id),step)
                self.assertAlmostEqual(loaded.latest_solid.volume,original.volume)

    def test_linked_sketch_uses_named_native_iso_and_archive(self):
        graph,base,plane,source,index,step=fixture()
        sketch=graph.results[source.id]
        (key,_),=named_surface_projection_lines(sketch)
        link,geometry=make_surface_projection(source.id,sketch,key,base.id,graph.latest_solid,index,
                                              graph.body_names[base.id],(0.,0.,-1.))
        self.assertEqual(link['direction_mode'],SPLINE_ISO_VECTOR_MODE)
        name,edge=geometry.edges[0]
        self.assertEqual(edge.geom_type,cad.GeomType.BEZIER)
        dest=Feature.create('Iso projection','planar_sketch',{'entities':[],'links':[link]},plane.id)
        built=graph.inserting(len(graph.features),[dest])
        with TemporaryDirectory() as loc:
            path=Path(loc,'project.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),SPLINE_ISO_VECTOR_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.results[dest.id].linked_edges[0][0],name)
        built.edit(source.id,parameters={**source.parameters,'points':{'0':[1.8,3.5],'1':[4.2,3.5]}})
        actual= built.results[dest.id].linked_edges[0][1]
        self.assertAlmostEqual(actual.position_at(0.).Y,3.5)


class SplineIsoVectorViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_panel_records_native_iso_projection_and_edit(self):
        graph,base,plane,source,index,step=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        panel=SplitFaceDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.face_indices={index}
        panel.selected_tools=list(step.parameters['tools'])
        panel.projection.setCurrentIndex(panel.projection.findData('vector'))
        panel.vector.setCurrentIndex(panel.vector.findData(step.parameters['split_axis']))
        panel.exact_projected.setChecked(True)
        panel.reverse_vector.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.feature_parameters(graph.body_names[base.id]),step.parameters)
        panel.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=SplitFaceDialog(manager,feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.exact_projected.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature_parameters(graph.body_names[base.id]),step.parameters)
        editor.reject()
        self.assertTrue(manager.undo_solid())
