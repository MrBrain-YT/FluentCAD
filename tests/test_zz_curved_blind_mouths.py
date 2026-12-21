"""Blind pocket healing restores an exact native curved opening, not a planar plug."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import HEAL_BLIND_POCKETS,HEAL_CURVED_MOUTHS,HEAL_CURVED_MOUTHS_VERSION,heal_blind_pockets
from UI.model.snapshot import load_snapshot,save_snapshot


def radial_cut(z=5.,radius=1.,axis=(0.,-1.,0.),length=5.):
    return cad.Solid.make_cylinder(radius,length,cad.Plane(origin=(0.,10.,z),z_dir=axis))


def picked_pocket(body):
    return [f for f in body.faces() if f.area<30. and 3.5<f.center().Z<6.5]


class CurvedMouthTest(unittest.TestCase):
    def test_selective_fill_keeps_unrelated_radial_hole_and_cylinder(self):
        cylinder=cad.Solid.make_cylinder(8.,14.)
        other=radial_cut(10.,.8)
        remaining=cylinder.cut(other)
        drilled=remaining.cut(radial_cut())
        picks=picked_pocket(drilled)
        self.assertEqual(len(picks),2)
        original=_brep(drilled)
        with self.assertRaisesRegex(ValueError,'pocket mouth'):
            heal_blind_pockets(drilled,picks)
        healed=heal_blind_pockets(drilled,picks,curved=True)
        self.assertAlmostEqual(healed.volume,remaining.volume,places=5)
        native,=(f for f in healed.faces() if f.geom_type==cad.GeomType.CYLINDER and f.area>100.)
        self.assertEqual(len(native.inner_wires()),1)
        self.assertAlmostEqual(BRepAdaptor_Surface(native.wrapped).Cylinder().Radius(),8.)
        self.assertTrue(healed.is_inside((0.,6.,5.)))
        self.assertFalse(healed.is_inside((0.,6.,10.)))
        self.assertEqual(_brep(drilled),original)

    def test_complete_native_rim_required_and_conical_stock_remains_conical(self):
        cone=cad.Solid.make_cone(8.,6.,14.)
        pocket=cone.cut(radial_cut())
        picks=picked_pocket(pocket)
        self.assertEqual(len(picks),2)
        with self.assertRaisesRegex(ValueError,'every wall and floor'):
            heal_blind_pockets(pocket,picks[:1],curved=True)
        result=heal_blind_pockets(pocket,picks,curved=True)
        self.assertAlmostEqual(result.volume,cone.volume,places=5)
        self.assertEqual(sum(f.geom_type==cad.GeomType.CONE for f in result.faces()),1)
        through=cone.cut(radial_cut(length=20.))
        with self.assertRaises(ValueError):
            heal_blind_pockets(through,picked_pocket(through),curved=True)

    def test_archive_roundtrip_keeps_native_mode_and_pinned_body_scope(self):
        stock=cad.Solid.make_cylinder(8.,14.).cut(radial_cut())
        root=_frozen(stock)
        start=FeatureGraph([root])
        source=start.latest_solid
        picks=picked_pocket(source)
        names=start.body_names[root.id]
        refs=[make_reference(root.id,source,'face',i,names,body_frame=True)
              for i,face in enumerate(source.faces()) if any(face.is_same(pick) for pick in picks)]
        for ref in refs:
            ref['track_survivors']=False
        step=Feature.create('Restore curved mouth','delete_face_heal',
                            {'target_faces':refs,HEAL_BLIND_POCKETS:True,HEAL_CURVED_MOUTHS:True},root.id)
        built=start.inserting(1,[step])
        self.assertEqual(built.body_names[step.id],names)
        with TemporaryDirectory() as work:
            path=Path(work)/'Curved pocket.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],HEAL_CURVED_MOUTHS_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.volume,built.latest_solid.volume,places=6)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'curved blind pocket healing archive'):
                load_snapshot(path,include_feature_graph=True)


class CurvedMouthViewportTest(unittest.TestCase):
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

    def test_native_delete_face_curved_mouth_preview_and_single_undo(self):
        root=_frozen(cad.Solid.make_cylinder(8.,14.).cut(radial_cut()))
        graph=FeatureGraph([root])
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        source=manager.current_part
        picks=picked_pocket(source)
        manager.selected_face_ids={i for i,f in enumerate(source.faces()) if any(f.is_same(pick) for pick in picks)}
        manager.selected_face_id=min(manager.selected_face_ids)
        panel=owner.open_face_edit('delete_face_heal')
        self.addCleanup(self.close_owned,panel)
        panel.heal_blind.setChecked(True)
        self.assertFalse(panel.ok.isEnabled())
        panel.heal_curved.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIs(manager.current_part,source)
        panel.ok.click()
        step=manager.parametric_graph.features[-1]
        editor=owner.open_face_edit('delete_face_heal',editing=step)
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.heal_curved.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
