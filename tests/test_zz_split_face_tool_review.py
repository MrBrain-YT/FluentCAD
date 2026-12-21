"""Adjusted native cutters remain associative and show exact region/seam measures."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.split_face import apply_face_patches,prepare_face_patches,split_face
from UI.model.split_face_groups import SPLIT_FACE_GROUPS,review_split_face_groups
from UI.model.split_face_review import native_face_area,patch_reviews
from UI.model.split_face_tool_options import SPLIT_FACE_TOOL_OPTIONS_VERSION
from UI.model.surface_body import SurfaceBody


def target_body():
    return cad.Solid.make_box(20.,16.,12.,cad.Plane(origin=(-10.,-8.,0.)))


def adjustment(offset,extend=False):
    return {BOUNDARY_TOOL_OPTIONS:{'offset':offset,'extend':extend}}


def plane(normal,origin=(0.,0.,0.)):
    return {'kind':'plane','normal':list(normal),'origin':list(origin)}


def select_face(shape,direction):
    i=next(i for i,f in enumerate(shape.faces()) if f.normal_at().dot(cad.Vector(direction))>.999)
    return {'kind':'face','index':i}


def top_regions(shape):
    return [face for face in shape.faces() if face.normal_at().Z>.999]


class FaceToolReviewTest(unittest.TestCase):
    def test_native_plane_offset_measures_two_unequal_exact_regions(self):
        shape=cad.Part([target_body()])
        original=_brep(shape)
        selected=select_face(shape,(0.,0.,1.))
        cutter={**plane((1.,0.,0.)),**adjustment('2 mm')}
        patches,seams=prepare_face_patches(shape,[selected],[cutter])
        review,=tuple(patch_reviews(patches))
        self.assertAlmostEqual(review.seam_length,16.)
        self.assertEqual(len(review.patches),2)
        self.assertEqual(sorted(round(a,7) for a in review.areas),[128.,192.])
        self.assertTrue(all(abs(edge.center().X-2.)<1.e-7 for edge in seams))
        rebuilt=apply_face_patches(shape,patches)
        self.assertAlmostEqual(rebuilt.volume,shape.volume)
        self.assertEqual(_brep(shape),original)

    def test_tiny_finite_planar_tool_requires_explicit_extension(self):
        shape=cad.Part([target_body()])
        top=select_face(shape,(0.,0.,1.))
        tool=cad.Face.make_rect(2.,2.,cad.Plane(origin=(0.,0.,12.),x_dir=(0.,1.,0.),z_dir=(1.,0.,0.)))
        selection={'kind':'surface','feature_id':'tiny'}
        with self.assertRaisesRegex(ValueError,'separate regions'):
            split_face(shape,top,[{**selection,**adjustment(2.)}],results={'tiny':SurfaceBody(tool)})
        result,seams=split_face(shape,top,[{**selection,**adjustment(-3.,True)}],
                                results={'tiny':SurfaceBody(tool)})
        self.assertEqual(len(top_regions(result)),2)
        self.assertAlmostEqual(seams[0].center().X,-3.)
        self.assertAlmostEqual(sum(native_face_area(f) for f in top_regions(result)),320.)

    def test_round_native_tool_uses_its_own_radius_and_full_trim_extension(self):
        shape=cad.Part([target_body()])
        top=select_face(shape,(0.,0.,1.))
        wall,=(f for f in cad.Solid.make_cylinder(2.,3.,angle=180.).faces() if f.geom_type==cad.GeomType.CYLINDER)
        tool={'kind':'surface','feature_id':'cyl',**adjustment(1.,True)}
        model,seams=split_face(shape,top,[tool],results={'cyl':SurfaceBody(wall)})
        areas = sorted(native_face_area(f) for f in top_regions(model))
        self.assertAlmostEqual(areas[0],math.pi*9.,places=6)
        self.assertAlmostEqual(areas[1],320.-math.pi*9.,places=6)
        self.assertAlmostEqual(sum(edge.length for edge in seams),2.*math.pi*3.,places=6)

    def test_per_group_tools_and_duplicate_forged_records_are_not_shared(self):
        shape=cad.Part([target_body()])
        a=select_face(shape,(0.,0.,1.))
        b=select_face(shape,(0.,0.,-1.))
        left={**plane((1.,0.,0.)),**adjustment(-3.)}
        right={**plane((1.,0.,0.)),**adjustment(4.)}
        result,seams,patches=review_split_face_groups(shape,None,(),[
            {'faces':[a],'tools':[left]},{'faces':[b],'tools':[right]}],{},include_patches=True)
        self.assertEqual({round(edge.center().X,6) for edge in seams},{-3.,4.})
        self.assertEqual(len(list(patch_reviews(patches))),2)
        self.assertEqual(len(result.faces()),len(shape.faces())+2)
        for malformed in ([left,right],[{**plane((1.,0.,0.)),**adjustment(0.,True)}],
                          [{'kind':'sketch','feature_id':'foo',**adjustment(2.)}]):
            with self.assertRaises(ValueError):
                split_face(shape,a,malformed)

    def test_graph_replays_typed_offset_formula_and_archives_group_tools(self):
        root=_frozen(target_body())
        prefix=FeatureGraph([root],{'toolshift':'2 mm'})
        names=prefix.body_names[root.id]
        source=prefix.latest_solid
        selections=[]
        for direction in ((0.,0.,1.),(0.,0.,-1.)):
            i=select_face(source,direction)['index']
            selections.append({'kind':'face','reference':make_reference(root.id,source,'face',i,names,body_frame=True)})
        settings=[{'faces':[target],'tools':[{**plane((1.,0.,0.)),**adjustment(offset)}]}
                  for target,offset in zip(selections,('toolshift','-toolshift'),strict=True)]
        step=Feature.create('Reviewed offsets','split_face',{SPLIT_FACE_GROUPS:settings},root.id)
        self.assertEqual(feature_dependencies(step),{root.id})
        graph=prefix.inserting(1,[step])
        graph.set_parameters({'toolshift':'3 mm'})
        self.assertEqual(sorted(round(f.area,6) for f in top_regions(graph.latest_solid)),[112.,208.])
        with TemporaryDirectory() as work:
            path=Path(work)/'Adjusted face split.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],SPLIT_FACE_TOOL_OPTIONS_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(sorted(round(f.area,6) for f in top_regions(restored.latest_solid)),[112.,208.])
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'adjusted Split Face tool archive'):
                load_snapshot(path,include_feature_graph=True)


class FaceToolReviewViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self,dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        if dialog is not None:
            dispose_viewport_test_widget(dialog)

    def test_review_patch_areas_and_select_preview_without_changing_original(self):
        root=_frozen(target_body())
        graph=FeatureGraph([root],{'toolshift':'2 mm'})
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        source=manager.current_part
        manager.selected_face_ids={select_face(source,(0.,0.,1.))['index']}
        panel=owner.open_split_face_command()
        self.addCleanup(self.close_owned,panel)
        panel.tool_kind.setCurrentIndex(panel.tool_kind.findData('plane'))
        plane_index=next(i for i in range(panel.tool_choices.count()) if 'YZ' in panel.tool_choices.itemText(i))
        panel.tool_choices.setCurrentIndex(plane_index)
        self.assertEqual(len(panel.selected_tools),1)
        self.assertTrue(panel.adjusted_tool_offset.apply_input('toolshift'))
        panel.apply_adjusted_tool.click()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        row=panel.patch_summary.topLevelItem(0)
        self.assertEqual(row.childCount(),2)
        self.assertIn('16',row.text(2))
        panel.patch_summary.setCurrentItem(row.child(0))
        self.assertFalse(panel.patch_actor.GetPickable())
        self.assertIs(manager.current_part,source)
        panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        step=manager.parametric_graph.features[-1]
        self.assertIn(BOUNDARY_TOOL_OPTIONS,step.parameters['tools'][0])
        owner.edit_split_face(step.id)
        editor=owner.active_operation_dialog
        self.addCleanup(self.close_owned,editor)
        self.assertEqual(editor.adjusted_tool_offset.stored_expression(),'toolshift')
        self.assertEqual(len(editor.reviewed_patches),1)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
