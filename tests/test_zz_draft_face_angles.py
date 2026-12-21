"""Independent Draft controls keep verified neutral lines and distinct inclinations."""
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
from UI.main.draft_dialog import DraftDialog
from UI.main.model_browser import ModelBrowser
from UI.model.draft_face_angles import (
    DRAFT_FACE_ANGLES,DRAFT_FACE_ANGLES_VERSION,WallAngles,draft_independent_angles,pack_draft_angle_rows,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot,save_snapshot


def stock():
    return cad.Solid.make_box(20.,18.,12.)


def walls(shape):
    return [next(i for i,f in enumerate(shape.faces()) if f.normal_at().dot(cad.Vector(direction))>.999)
            for direction in ((1.,0.,0.),(0.,1.,0.))]


def inclinations(shape,coordinate):
    return [math.degrees(math.asin(f.normal_at().Z)) for f in shape.faces()
            if list(f.normal_at())[coordinate]>.8]


class DraftAnglesGeometryTest(unittest.TestCase):
    def test_adjacent_walls_draft_simultaneously_with_two_inclinations(self):
        shape=stock()
        original=_brep(shape)
        a,b=walls(shape)
        result=draft_independent_angles(shape,[a,b],cad.Plane.XY,WallAngles(4.),{b:WallAngles(8.)})
        first,=inclinations(result,0)
        second,=inclinations(result,1)
        self.assertAlmostEqual(first,4.)
        self.assertAlmostEqual(second,8.)
        self.assertAlmostEqual(result.bounding_box().max.X,20.)
        self.assertAlmostEqual(result.bounding_box().max.Y,18.)
        self.assertEqual(_brep(shape),original)

    def test_parting_halves_keep_neutral_section_and_independent_angles(self):
        shape=stock()
        a,b=walls(shape)
        section=cad.Plane(origin=(0.,0.,5.))
        for flip in (False,True):
            with self.subTest(flip=flip):
                result=draft_independent_angles(shape,[a,b],section,WallAngles(4.,2.),{b:WallAngles(8.,3.)},
                                                sides='two',mode='parting',flip=flip)
                a1,a2=sorted(inclinations(result,0))
                b1,b2=sorted(inclinations(result,1))
                self.assertAlmostEqual(a1,-4. if flip else -2.)
                self.assertAlmostEqual(a2,2. if flip else 4.)
                self.assertAlmostEqual(b1,-8. if flip else -3.)
                self.assertAlmostEqual(b2,3. if flip else 8.)
                self.assertTrue(result.is_inside((19.99,17.99,5.)))
                self.assertFalse(result.is_inside((20.01,17.99,5.)))

    def test_invalid_face_and_unchanged_review_rejected(self):
        shape=stock()
        a,b=walls(shape)
        invalid=next(i for i,f in enumerate(shape.faces()) if f.normal_at().Z>.999)
        with self.assertRaisesRegex(ValueError,'selected|distinct'):
            draft_independent_angles(shape,[a],cad.Plane.XY,WallAngles(4.),{b:WallAngles(8.)})
        with self.assertRaisesRegex(ValueError,'parallel'):
            draft_independent_angles(shape,[a,invalid],cad.Plane.XY,WallAngles(4.),{invalid:WallAngles(8.)})
        with self.assertRaisesRegex(ValueError,'unchanged'):
            draft_independent_angles(shape,[a,b],cad.Plane.XY,WallAngles(4.),{b:WallAngles(0.)})

    def test_expression_replays_to_named_wall_and_roundtrips(self):
        root=_frozen(stock())
        prefix=FeatureGraph([root],{'taper':'8 deg'})
        source=prefix.latest_solid
        names=prefix.body_names[root.id]
        a,b=walls(source)
        params={'draft_type':'fixed','pull':{'kind':'plane','origin':[0.,0.,0.],'normal':[0.,0.,1.]},
                'faces':[{'kind':'face','reference':make_reference(root.id,source,'face',i,names,body_frame=True)}
                         for i in (a,b)],'sides':'one','angle':4.,'angle_mode':'relative','flip':False,
                DRAFT_FACE_ANGLES:pack_draft_angle_rows({b:('taper',0.)},source,root.id,names,'one')}
        step=Feature.create('Distinct inclinations','draft',params,root.id)
        built=prefix.inserting(1,[step])
        self.assertAlmostEqual(inclinations(built.latest_solid,1)[0],8.)
        built.set_parameters({'taper':'12 deg'})
        self.assertAlmostEqual(inclinations(built.latest_solid,1)[0],12.)
        with TemporaryDirectory() as work:
            path=Path(work)/'Independent draft.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],DRAFT_FACE_ANGLES_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertAlmostEqual(inclinations(restored.latest_solid,1)[0],12.)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'independent Draft angles archive'):
                load_snapshot(path,include_feature_graph=True)


class DraftAnglesViewportTest(unittest.TestCase):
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

    def test_native_draft_panel_set_wall_angle_reopen_and_undo(self):
        root=_frozen(stock())
        graph=FeatureGraph([root],{'taper':'8 deg'})
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        source=manager.current_part
        a,b=walls(source)
        manager.selected_face_ids={a,b}
        manager.selected_face_id=a
        owner.command_actions['draft'].trigger()
        panel=owner.active_operation_dialog
        self.addCleanup(self.close_owned,panel)
        panel.select_datum('pull',{'kind':'plane','origin':[0.,0.,0.],'normal':[0.,0.,1.]})
        panel.angle_face.setCurrentIndex(panel.angle_face.findData(b))
        self.assertTrue(panel.angle_override.apply_input('taper'))
        panel.set_angle.click()
        self.assertIs(manager.current_part,source)
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertAlmostEqual(inclinations(panel.result_shape,1)[0],8.)
        panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        step=manager.parametric_graph.features[-1]
        editor=DraftDialog(manager,owner.model_browser,owner.window,editing=step)
        owner.show_scene_operation(editor,'Edit Draft')
        self.addCleanup(self.close_owned,editor)
        editor.angle_face.setCurrentIndex(editor.angle_face.findData(b))
        self.assertEqual(editor.angle_override.stored_expression(),'taper')
        editor.reset_angle.click()
        self.assertFalse(editor.individual)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
