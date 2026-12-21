"""Simultaneous concentric Draft angles are exact and preserve the neutral annulus."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep,_frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.main.draft_dialog import DraftDialog
from UI.main.model_browser import ModelBrowser
from UI.model.draft_face_angles import (
    DRAFT_FACE_ANGLES,WallAngles,draft_independent_angles,pack_draft_angle_rows,
)
from UI.model.draft_round_pair import ROUND_PAIR_ANGLES,ROUND_PAIR_ANGLES_VERSION
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.round_draft import ROUND_DRAFT_FLAG
from UI.model.snapshot import load_snapshot,save_snapshot


def tube():
    outside=cad.Solid.make_cylinder(9.,12.)
    bore=cad.Solid.make_cylinder(4.,14.,cad.Plane(origin=(0.,0.,-1.)))
    return outside.cut(bore)


def shoulders(stock):
    cylinders=[i for i,f in enumerate(stock.faces()) if f.geom_type==cad.GeomType.CYLINDER]
    return sorted(cylinders,key=lambda i:-stock.faces()[i].radius)


def disk_radii(stock,z):
    caps=[f for f in stock.faces() if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-z)<1.e-7]
    assert len(caps)==1,caps
    return tuple(sorted(e.radius for e in caps[0].edges()))


def frustum(a,b,h):
    return math.pi*h*(a*a+a*b+b*b)/3.


def review(stock,outer,inner,*,parting=False):
    a,b=shoulders(stock)
    neutral=cad.Plane(origin=(0.,0.,6. if parting else 0.))
    return draft_independent_angles(stock,[a,b],neutral,outer,{b:inner},round_pairs=True,
                                    mode='parting' if parting else 'fixed',sides='two' if parting else 'one')


class RoundDraftPairTest(unittest.TestCase):
    def test_exact_common_neutral_ring_on_coaxial_cylinder(self):
        stock=tube()
        original=_brep(stock)
        result=review(stock,WallAngles(4.),WallAngles(7.))
        bottom=disk_radii(result,0.)
        top=disk_radii(result,12.)
        desired=(4.+12.*math.tan(math.radians(7.)),9.-12.*math.tan(math.radians(4.)))
        self.assertEqual(bottom,(4.,9.))
        for actual,goal in zip(top,desired,strict=True):
            self.assertAlmostEqual(actual,goal,places=7)
        self.assertAlmostEqual(result.volume,frustum(9.,desired[1],12.)-frustum(4.,desired[0],12.),places=6)
        self.assertEqual(_brep(stock),original)

    def test_two_sided_result_matches_each_wall_at_both_ends(self):
        result=review(tube(),WallAngles(4.,3.),WallAngles(8.,6.),parting=True)
        for end,outer,inner in ((0.,3.,6.),(12.,4.,8.)):
            ri,ro=disk_radii(result,end)
            self.assertAlmostEqual(ri,4.+6.*math.tan(math.radians(inner)))
            self.assertAlmostEqual(ro,9.-6.*math.tan(math.radians(outer)))
        self.assertTrue(result.is_inside((8.99,0.,6.)))
        self.assertFalse(result.is_inside((3.99,0.,6.)))
        slopes=sorted(abs(math.degrees(BRepAdaptor_Surface(f.wrapped).Cone().SemiAngle()))
                      for f in result.faces() if f.geom_type==cad.GeomType.CONE)
        self.assertEqual([round(slope,7) for slope in slopes],[3.,4.,6.,8.])

    def test_simultaneous_expansion_can_pass_through_old_outer_wall(self):
        # Both final radii increase, with the new bore extending beyond the
        # original exterior; performing the change on the bore first fails.
        result=review(tube(),WallAngles(-30.),WallAngles(32.))
        inner,outer=disk_radii(result,12.)
        self.assertGreater(inner,9.)
        self.assertLess(inner,outer)
        with self.assertRaisesRegex(ValueError,'intersect|zero wall'):
            review(tube(),WallAngles(20.),WallAngles(20.))

    def test_archive_roundtrip_even_after_formula_converges(self):
        root=_frozen(tube())
        prefix=FeatureGraph([root],{'innerdraft':'7 deg'})
        shape=prefix.latest_solid
        names=prefix.body_names[root.id]
        a,b=shoulders(shape)
        refs=[{'kind':'face','reference':make_reference(root.id,shape,'face',i,names,body_frame=True)} for i in (a,b)]
        params={'draft_type':'fixed','pull':{'kind':'plane','origin':[0.,0.,0.],'normal':[0.,0.,1.]},
                'faces':refs,'sides':'one','angle':4.,'angle_mode':'relative','flip':False,
                ROUND_DRAFT_FLAG:True,ROUND_PAIR_ANGLES:True,
                DRAFT_FACE_ANGLES:pack_draft_angle_rows({b:('innerdraft',0.)},shape,root.id,names,'one')}
        step=Feature.create('Independent cone inclinations','draft',params,root.id)
        graph=prefix.inserting(1,[step])
        graph.set_parameters({'innerdraft':'4 deg'})
        self.assertAlmostEqual(disk_radii(graph.latest_solid,12.)[0],4.+12.*math.tan(math.radians(4.)))
        with TemporaryDirectory() as work:
            path=Path(work)/'Concentric draft.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],ROUND_PAIR_ANGLES_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.volume,graph.latest_solid.volume,places=6)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'independent concentric Draft archive'):
                load_snapshot(path,include_feature_graph=True)


class RoundDraftPairViewportTest(unittest.TestCase):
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

    def test_native_round_wall_override_enters_new_recipe_and_keeps_source(self):
        root=_frozen(tube())
        graph=FeatureGraph([root],{'innerdraft':'7 deg'})
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        source=manager.current_part
        a,b=shoulders(source)
        manager.selected_face_ids={a,b}
        manager.selected_face_id=a
        owner.command_actions['draft'].trigger()
        panel=owner.active_operation_dialog
        self.addCleanup(self.close_owned,panel)
        panel.select_datum('pull',{'kind':'plane','origin':[0.,0.,0.],'normal':[0.,0.,1.]})
        panel.angle_face.setCurrentIndex(panel.angle_face.findData(b))
        self.assertTrue(panel.angle_override.apply_input('innerdraft'))
        panel.set_angle.click()
        self.assertIs(manager.current_part,source)
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertTrue(panel.parameters()[ROUND_PAIR_ANGLES])
        panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        step=manager.parametric_graph.features[-1]
        editor=DraftDialog(manager,owner.model_browser,owner.window,editing=step)
        owner.show_scene_operation(editor,'Edit Draft')
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.parameters()[ROUND_PAIR_ANGLES])
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
