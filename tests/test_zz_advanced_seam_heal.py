"""Advanced seam healing recognizes native matching toroidal/spline surfaces."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.advanced_seam_domains import HEAL_ADVANCED_PARTITIONS,HEAL_ADVANCED_PARTITIONS_VERSION,advanced_same_domain
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_face_partitions import HEAL_PARTITIONS,heal_face_partitions
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.split_face import split_face


def split_torus():
    original=cad.Solid.make_torus(8.,2.)
    shape,_=split_face(original,{'kind':'face','index':0},
                       [{'kind':'plane','origin':[0.,0.,0.],'normal':[0.,0.,1.]}])
    return shape


def freeform(offset=0.):
    return cad.Face.make_surface_from_array_of_points(
        [[cad.Vector(x,y,.012*x*x+.016*y*y+offset) for y in (-14.,-5.,5.,14.)]
         for x in (-14.,-5.,5.,14.)])


def section(face,plane):
    operation=BRepAlgoAPI_Section(face.wrapped,cad.Face.make_rect(60.,60.,plane).wrapped)
    return tuple(cad.Compound(operation.Shape()).edges())


class AdvancedSeamGeometryTest(unittest.TestCase):
    def test_exact_complete_toroidal_support_without_unrelated_solid_changes(self):
        shape,other=split_torus(),cad.Solid.make_box(3.,3.,3.).translate((40.,0.,0.))
        part=cad.Part([shape.solids()[0],other])
        before=_brep(part)
        picks=[i for i,f in enumerate(part.faces()) if f.geom_type==cad.GeomType.TORUS]
        self.assertEqual(len(picks),2)
        with self.assertRaisesRegex(ValueError,'removable seam'):
            heal_face_partitions(part,picks)
        healed=heal_face_partitions(part,picks,advanced=True)
        self.assertEqual(len(healed.solids()[0].faces()),1)
        self.assertTrue(healed.solids()[1].is_same(other))
        self.assertAlmostEqual(healed.solids()[0].volume,2.*math.pi**2*8.*4.,places=6)
        self.assertEqual(_brep(part),before)

    def test_matching_spline_coefficients_not_a_coplanar_or_nearby_guess(self):
        first=freeform()
        edge,=section(first,cad.Plane.YZ)
        duplicate=freeform()
        nearby=freeform(.08)
        self.assertTrue(advanced_same_domain(first,duplicate,edge,1.e-7))
        self.assertFalse(advanced_same_domain(first,nearby,edge,1.e-7))
        self.assertFalse(advanced_same_domain(first,-duplicate,edge,1.e-7))
        self.assertFalse(advanced_same_domain(first,cad.Face.make_rect(20.,20.),edge,1.e-7))

    def test_snapshot_replay_uses_advanced_mode_for_pinned_regions(self):
        root=_frozen(split_torus().solids()[0])
        graph=FeatureGraph([root])
        shape=graph.latest_solid
        names=graph.body_names[root.id]
        refs=[make_reference(root.id,shape,'face',i,names,body_frame=True) for i in range(len(shape.faces()))]
        for ref in refs:
            ref['track_survivors']=False
        step=Feature.create('Heal torus seam','delete_face_heal',
                            {'target_faces':refs,HEAL_PARTITIONS:True,HEAL_ADVANCED_PARTITIONS:True},root.id)
        built=graph.inserting(1,[step])
        self.assertEqual(built.body_names[step.id],names)
        with TemporaryDirectory() as work:
            path=Path(work)/'Heal native periodic seam.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],HEAL_ADVANCED_PARTITIONS_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(len(restored.latest_solid.faces()),1)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'advanced seam healing archive'):
                load_snapshot(path,include_feature_graph=True)


class AdvancedSeamViewportTest(unittest.TestCase):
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

    def test_native_torus_seam_uses_dedicated_option_and_previews_undo(self):
        root=_frozen(split_torus().solids()[0])
        graph=FeatureGraph([root])
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        source=manager.current_part
        manager.selected_face_ids={0,1}
        manager.selected_face_id=0
        panel=owner.open_face_edit('delete_face_heal')
        self.addCleanup(self.close_owned,panel)
        panel.heal_partitions.setChecked(True)
        self.assertFalse(panel.ok.isEnabled())
        panel.heal_advanced_seams.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIs(manager.current_part,source)
        self.assertEqual(len(panel.result_shape.faces()),1)
        panel.ok.click()
        step=manager.parametric_graph.features[-1]
        editor=owner.open_face_edit('delete_face_heal',editing=step)
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.heal_advanced_seams.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
