"""Replace Face across exact cylindrical, conical and spherical support families."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.replace_round_support import SPHERICAL_BAND_TRANSITION,SPHERICAL_BAND_TRANSITION_ARCHIVE,replace_round_band
from UI.model.round_surface_support import support_of
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def face(body,kind):
    return next(f for f in body.faces() if f.geom_type==kind)


def fixture():
    cylinder=cad.Solid.make_cylinder(3.,4.,cad.Plane((0.,0.,-2.)))
    sphere=cad.Solid.make_sphere(5.,cad.Plane((0.,0.,.4)))
    base=_frozen(cylinder,sphere)
    graph=FeatureGraph([base])
    solid=graph.latest_solid
    sphere_index=next(i for i,f in enumerate(solid.faces()) if f.geom_type==cad.GeomType.SPHERE)
    extracted=Feature.create('Sphere tool',EXTRACT_SOLID_FACE_KIND,
                {'face':solid_face_extraction_reference(graph,sphere_index)},base.id)
    graph=graph.inserting(len(graph.features),[extracted])
    index=next(i for i,f in enumerate(solid.faces()) if f.geom_type==cad.GeomType.CYLINDER)
    ref=dict(make_reference(base.id,solid,'face',index,graph.body_names[base.id],body_frame=True),track_survivors=False)
    args={'target_faces':[ref],'replacement':{'kind':'surface','feature_id':extracted.id},
          'extend_replacement':False,SPHERICAL_BAND_TRANSITION:True}
    return graph,base,extracted,index,Feature.create('Coaxial spherical band','replace_face',args,base.id)


class SphericalBandTransitionTest(unittest.TestCase):
    def test_exact_cylinder_sphere_and_conical_reverse_keep_fixed_end_planes(self):
        old=cad.Solid.make_cylinder(3.,4.,cad.Plane((0.,0.,-2.)))
        tool=cad.Solid.make_sphere(5.,cad.Plane((0.,0.,.4)))
        old_face=face(old,cad.GeomType.CYLINDER)
        new_face=face(tool,cad.GeomType.SPHERE)
        before=_brep(old),_brep(tool)
        band=replace_round_band(old,old_face,new_face,transition=True)
        self.assertAlmostEqual(band.volume,math.pi*(100.-((1.6**3-(-2.4)**3)/3.)),places=6)
        self.assertEqual(sorted(round(f.center().Z,7) for f in band.faces() if f.geom_type==cad.GeomType.PLANE),[-2.,2.])
        cone=cad.Solid.make_cone(2.,4.,4.,cad.Plane((0.,0.,-2.)))
        rebuilt=replace_round_band(band,face(band,cad.GeomType.SPHERE),face(cone,cad.GeomType.CONE),transition=True)
        self.assertAlmostEqual(rebuilt.volume,cone.volume,places=7)
        self.assertEqual((_brep(old),_brep(tool)),before)

    def test_rotated_reversed_patch_and_finite_coverage(self):
        old=cad.Solid.make_cone(3.,2.,4.,cad.Plane((0.,0.,-2.)))
        patch=cad.Solid.make_sphere(5.,cad.Plane((0.,0.,.4)),-10.,10.,140.)
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_round_band(old,face(old,cad.GeomType.CONE),face(patch,cad.GeomType.SPHERE),transition=True)
        expected=replace_round_band(old,face(old,cad.GeomType.CONE),face(patch,cad.GeomType.SPHERE),
                                    transition=True,extend=True)
        pose=cad.Location((20.,-3.,6.),(22.,-41.,30.))
        body=old.moved(pose)
        result=replace_round_band(body,face(body,cad.GeomType.CONE),-face(patch,cad.GeomType.SPHERE).moved(pose),
                                  transition=True,extend=True)
        self.assertAlmostEqual(result.volume,expected.volume,places=6)
        bottom,top=sorted((f.center().dot(support_of(face(result,cad.GeomType.SPHERE)).axis)
                           for f in result.faces() if f.geom_type==cad.GeomType.PLANE))
        self.assertAlmostEqual(top-bottom,4.,places=7)

    def test_no_whole_sphere_axis_shift_or_endpoint_collapse(self):
        old=cad.Solid.make_cylinder(3.,4.,cad.Plane((0.,0.,-2.)))
        for sphere,message in ((cad.Solid.make_sphere(5.,cad.Plane((.1,0.,0.))),'lie on'),
                               (cad.Solid.make_sphere(2.),'beyond')):
            with self.assertRaisesRegex(ValueError,message):
                replace_round_band(old,face(old,cad.GeomType.CYLINDER),face(sphere,cad.GeomType.SPHERE),
                                   transition=True,extend=True)
        with self.assertRaisesRegex(ValueError,'two unchanged planar'):
            sphere=cad.Solid.make_sphere(3.)
            replace_round_band(sphere,face(sphere,cad.GeomType.SPHERE),face(old,cad.GeomType.CYLINDER),
                               transition=True,extend=True)

    def test_exact_graph_archive_preserves_tool_and_pinned_target(self):
        graph,base,tool,index,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        invalid=replace(step,parameters={**step.parameters,'target_faces':[dict(step.parameters['target_faces'][0],track_survivors=True)]})
        with self.assertRaisesRegex(ValueError,'pinned'):
            graph.inserting(len(graph.features),[invalid])
        with TemporaryDirectory() as loc:
            file=Path(loc,'round-transition.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),SPHERICAL_BAND_TRANSITION_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)

    def test_actual_replace_face_panel_stores_mixed_support_marker(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,tool,index,step=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids={index}
        manager.selected_face_id=index
        dialog=FaceEditDialog(manager,'replace_face')
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.replacement.setCurrentIndex(dialog.replacement.findData(step.parameters['replacement']))
        dialog.extend.setChecked(False)
        dialog.refresh()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.candidate.features[-1].parameters,step.parameters)
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
