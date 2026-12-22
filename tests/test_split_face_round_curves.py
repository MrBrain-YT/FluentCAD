import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.split_face import split_face
from UI.model.split_face_groups import SPLIT_FACE_GROUPS,review_split_face_groups
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from UI.model.split_face_round_curves import CLOSEST_ROUND_CURVES_SPLIT,CLOSEST_ROUND_CURVES_SPLIT_VERSION
from UI.model.snapshot import save_snapshot,load_snapshot
from test_zz_split_face_projected_edges import target_ref,index_of
from test_round_face_modifications import _brep,_frozen
from test_sheet_base_flange import archive_version


def model(*,second=False):
    first=cad.Solid.make_cylinder(5.,10.,cad.Plane((0.,0.,-5.)))
    bodies=[first]
    if second:
        bodies.append(cad.Solid.make_cylinder(4.,8.,cad.Plane((20.,0.,-4.))))
    stock=_frozen(*bodies)
    plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,1.]})
    names=[f'p{i}' for i in range(8)]
    points={name:[7.*math.cos(t)+.3,4.*math.sin(t)-.2] for name,t in zip(names,np.linspace(0.,math.tau,9)[:-1])}
    spline=Feature.create('Transverse fit spline','planar_sketch',{'points':points,
             'entities':[{'type':'fit_spline','points':names,'fit_closed':True}]},plane.id)
    ellipse=Feature.create('Offset ellipse','planar_sketch',{'points':{'c':[20.5,0.]},
                     'entities':[{'type':'ellipse','center':'c','radius_x':7.,'radius_y':3.,
                                  'rotation':0.}]},plane.id)
    graph=FeatureGraph([stock,plane,spline,ellipse])
    return graph,stock,plane,spline,ellipse


def exact_args(graph,stock,tool,index):
    return {'faces':[target_ref(graph,stock,index)],'tools':[{'kind':'sketch','feature_id':tool.id}],
            'split_projection':'closest',EXACT_SPLIT_PROJECTION:True,CLOSEST_ROUND_CURVES_SPLIT:True}


class SplitRoundCurveTest(unittest.TestCase):
    def assert_ring_split(self,source,result,seam,radius,z):
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),len(source.solids()))
        self.assertEqual(len(result.faces()),len(source.faces())+1)
        self.assertAlmostEqual(result.volume,source.volume,places=7)
        self.assertEqual(seam.geom_type,cad.GeomType.CIRCLE)
        self.assertTrue(seam.is_closed)
        self.assertAlmostEqual(seam.radius,radius)
        self.assertAlmostEqual(seam.position_at(.3).Z,z,places=6)

    def test_native_transverse_closed_spline_cuts_cylinder_into_two_patches(self):
        graph,stock,_,spline,_=model()
        source=graph.latest_solid
        before=_brep(source)
        index=index_of(source,cad.GeomType.CYLINDER)
        args=exact_args(graph,stock,spline,index)
        result,seams=split_face(source,args['faces'],args['tools'],source_id=stock.id,
                              names=graph.body_names[stock.id],results=graph.results,projection='closest',
                              exact_projected=True,closest_round_curves=True)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()),len(source.faces())+1)
        self.assertAlmostEqual(result.volume,source.volume,places=7)
        self.assertAlmostEqual(sum(edge.length for edge in seams),10.*math.pi,places=6)
        for edge in seams:
            self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
            self.assertAlmostEqual(edge.radius,5.)
            self.assertAlmostEqual(edge.position_at(.3).Z,1.)
        self.assertEqual(_brep(source),before)
        self.assertEqual(len([face for face in result.faces() if face.geom_type==cad.GeomType.CYLINDER]),2)

    def test_ellipse_and_spline_independent_groups_and_undoable_timeline(self):
        graph,stock,plane,spline,ellipse=model(second=True)
        source=graph.latest_solid
        indices=[i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.CYLINDER]
        rows=[exact_args(graph,stock,tool,index) for tool,index in zip((spline,ellipse),indices,strict=True)]
        result,seams=review_split_face_groups(source,stock.id,graph.body_names[stock.id],rows,graph.results)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()),len(source.faces())+2)
        self.assertAlmostEqual(result.volume,source.volume,places=7)
        self.assertEqual(sorted(set(round(s.radius,5) for s in seams)),[4.,5.])
        self.assertAlmostEqual(sum(s.length for s in seams),18.*math.pi,places=6)
        split=Feature.create('Closest curves','split_face',{SPLIT_FACE_GROUPS:rows},stock.id)
        built=graph.inserting(len(graph.features),[split])
        self.assertEqual(built.body_names[split.id],graph.body_names[stock.id])
        with TemporaryDirectory() as loc:
            path=Path(loc,'closest-round-split.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),CLOSEST_ROUND_CURVES_SPLIT_VERSION)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            from zipfile import ZipFile
            import json
            with ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as archive:
                for name,data in files.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'extended closest round curve'):
                load_snapshot(path,include_feature_graph=True)
        loaded.edit(plane.id,parameters={'origin':[0.,0.,2.]})
        self.assertFalse(loaded.blocked)
        self.assertAlmostEqual(loaded.latest_solid.volume,source.volume,places=7)
        for body,r in zip(loaded.latest_solid.solids(),(5.,4.)):
            rings=[edge for edge in body.edges() if edge.geom_type==cad.GeomType.CIRCLE
                   and abs(edge.radius-r)<1.e-7 and abs(edge.position_at(.2).Z-2.)<1.e-7]
            self.assertAlmostEqual(sum(edge.length for edge in rings),math.tau*r,places=6)
        self.assertIn(split.id,loaded.with_suppression([spline.id],True).blocked)

    def test_rim_only_projection_and_invalid_mode_never_claim_split(self):
        graph,stock,plane,spline,_=model()
        graph.edit(plane.id,parameters={'origin':[0.,0.,20.]})
        source=graph.latest_solid
        before=_brep(source)
        args=exact_args(graph,stock,spline,index_of(source,cad.GeomType.CYLINDER))
        for mode,exact in (('closest',True),('closest',False),('sketch_normal',True)):
            with self.subTest(mode=mode,exact=exact),self.assertRaises(ValueError):
                split_face(source,args['faces'],args['tools'],source_id=stock.id,names=graph.body_names[stock.id],
                           results=graph.results,projection=mode,exact_projected=exact,closest_round_curves=True)
        self.assertEqual(_brep(source),before)

    def test_native_capped_spherical_band_accepts_exact_coaxial_latitude_cut(self):
        sphere=cad.Solid.make_sphere(5.,angle1=-45.,angle2=60.)
        stock=_frozen(sphere)
        plane=Feature.create('Plane','datum_plane',{'origin':[0.,0.,1.]})
        circle=Feature.create('Circle','planar_sketch',{'points':{'C':[0.,0.]},
                               'entities':[{'type':'circle','center':'C','radius':7.}]},plane.id)
        graph=FeatureGraph([stock,plane,circle])
        source=graph.latest_solid
        args=exact_args(graph,stock,circle,index_of(source,cad.GeomType.SPHERE))
        result,(seam,)=split_face(source,args['faces'],args['tools'],source_id=stock.id,names=graph.body_names[stock.id],
                                results=graph.results,projection='closest',exact_projected=True,closest_round_curves=True)
        self.assert_ring_split(source,result,seam,35./math.sqrt(50.),5./math.sqrt(50.))

    def test_real_dialog_preview_new_recipe_commit_reopen_and_undo(self):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        graph,stock,plane,spline,_=model()
        manager.install_parametric_graph(graph,reset_history=True)
        shape=manager.current_part
        index=index_of(shape,cad.GeomType.CYLINDER)
        owner.command_actions['split_face'].trigger()
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.face_indices={index}
        dialog.selected_tools=[{'kind':'sketch','feature_id':spline.id}]
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('sketch'))
        dialog.projection.setCurrentIndex(dialog.projection.findData('closest'))
        dialog.exact_projected.setChecked(True)
        dialog.closest_round_curves.setChecked(True)
        dialog.pick_mode=None
        dialog.update_preview()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(),dialog.message.text())
        self.assertIs(manager.current_part,shape)
        self.assertTrue(dialog.feature_parameters(dialog.names)[CLOSEST_ROUND_CURVES_SPLIT])
        dialog.accept()
        result=manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[CLOSEST_ROUND_CURVES_SPLIT])
        owner.edit_split_face(result.id)
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.closest_round_curves.isChecked())
        self.assertTrue(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
