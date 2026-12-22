"""Public feature graph and actual Sweep panel on independent guide surfaces."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_support import surface_support_reference
from UI.model.sketch_sweep import sweep_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE
from UI.model.sweep_surface_guide import (
    guide_choices, INDEPENDENT_GUIDE_ARCHIVE, independent_guide_reference,
    resolve_independent_guide, validate_independent_guide,
)
from UI.model.surface_body import SurfaceBody, SewnSurfaceBody
from UI.model.sweep_interior_guide import INTERIOR_GUIDE
from test_sheet_base_flange import archive_version
from test_planar_patch_surface import _brep
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as native_fixture


def fixture(curved=False):
    if curved:
        entities = [{'type': 'arc', 'points': ['a','b','m']}]
        points = {'a': [5.,0.], 'm': [0.,5.], 'b': [-5.,0.]}
    else:
        entities = [{'type':'line','points':['a','b']}]
        points = {'a':[-4.,5.], 'b':[4.,5.]}
    xy = Feature.create('Guide source plane','datum_plane',{'origin':[0.,0.,0.]})
    border = Feature.create('Surface generatrix','planar_sketch',{'points':points,'entities':entities},xy.id)
    section_plane = Feature.create('Section plane','datum_plane',{'origin':[0.,5.,1.]})
    section = Feature.create('Section','planar_sketch',{'points':{'c':[0.,0.]},
                             'entities':[{'type':'circle','center':'c','radius':.45}]},section_plane.id)
    axial = Feature.create('Path plane','datum_plane',{'origin':[0.,5.,0.],
                           'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    path = Feature.create('Sweep path','planar_sketch',{'points':{'a':[0.,1.],'b':[0.,'end']},
                          'entities':[{'type':'line','points':['a','b']}]},axial.id)
    first = FeatureGraph([xy,border,section_plane,section,axial,path],{'end':7.,'height':10.,'fraction':.5})
    border_key = next(key[1] for key,_ in sweep_curves(first.results) if key[0]==border.id)
    support = Feature.create('Independent native guide','extrude_surface',
                             {'segment_key':border_key,'distance':'height'},border.id)
    graph = first.inserting(len(first.features),[support])
    key = next(key for key,_ in sweep_curves(graph.results) if key[0]==path.id)
    ref = surface_support_reference(support.id,graph.results[support.id],0)
    args = {'profile':0,'path':[list(key)],'guide_surface':{'kind':'surface','reference':ref},
            CERTIFIED_GUIDE_SURFACE:True,'fraction':'fraction'}
    if curved:
        args[INTERIOR_GUIDE] = True
    sweep = Feature.create('Surface-guided Sweep','sweep',args,section.id)
    return graph,support,section,key,sweep


class IndependentGuideGraphTest(unittest.TestCase):
    def test_create_planar_no_solid_stock_parameter_rebuild_and_dependency(self):
        graph,surface,section,key,step = fixture()
        self.assertIsNone(graph.latest_solid_id)
        original = _brep(graph.results[surface.id].face)
        built = graph.inserting(len(graph.features),[step])
        self.assertEqual(len(built.latest_solid.solids()),1)
        self.assertAlmostEqual(built.latest_solid.volume,math.pi*.45**2*3.,places=6)
        self.assertEqual(_brep(graph.results[surface.id].face),original)
        self.assertIn(surface.id,feature_dependencies(step))
        self.assertEqual(built.deletion_order(surface.id),[surface,step])
        changed = built.with_suppression([surface.id],True)
        self.assertIn(step.id,changed.blocked)
        self.assertIsNone(changed.latest_solid)
        revived = changed.with_suppression([surface.id],False)
        self.assertAlmostEqual(revived.latest_solid.volume,built.latest_solid.volume,places=7)
        revived.set_parameters({'end':9.,'height':12.,'fraction':.75})
        self.assertAlmostEqual(revived.latest_solid.volume,math.pi*.45**2*6.,places=6)
        self.assertEqual(revived.features[-1],step)

    def test_curved_independent_surface_interior_guide_requires_exact_proof(self):
        graph,surface,section,key,step = fixture(True)
        support = graph.results[surface.id].face
        self.assertEqual(support.geom_type,cad.GeomType.CYLINDER)
        before = _brep(support)
        built = graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(built.latest_solid.volume,math.pi*.45**2*3.,places=6)
        self.assertEqual(_brep(support),before)
        no_interior = dict(step.parameters)
        del no_interior[INTERIOR_GUIDE]
        with self.assertRaisesRegex(ValueError,'boundary edges'):
            graph.inserting(len(graph.features),[replace(step,parameters=no_interior)])
        changed = built.with_suppression([surface.id],True)
        self.assertIn(step.id,changed.blocked)

    def test_invalid_ref_and_unreviewed_mode_fail_before_geometry(self):
        graph,surface,section,key,step = fixture()
        ref = step.parameters['guide_surface']['reference']
        cases = [
            {'guide_surface':{'kind':'surface','reference':{**ref,'geometry':'CYLINDER'}}},
            {'guide_surface':{'kind':'surface','reference':{**ref,'member':'arbitrary'}}},
            {'guide_surface':{'kind':'surface','reference':{**ref,'feature_id':section.id}}},
            {'guide_surface':{'kind':'surface','reference':ref,'ordinal':0}},
            {CERTIFIED_GUIDE_SURFACE:False},
            {'guide_surface':{'kind':'surface','reference':{**ref,'feature_id':step.id}}},
        ]
        for change in cases:
            with self.subTest(change=change):
                invalid = replace(step,parameters={**step.parameters,**change})
                with self.assertRaises(ValueError):
                    graph.inserting(len(graph.features),[invalid])
        built = graph.inserting(len(graph.features),[step])
        with self.assertRaises(ValueError):
            built.set_parameters({'end':9.,'height':2.,'fraction':1.})
        self.assertAlmostEqual(built.latest_solid.volume,math.pi*.45**2*3.,places=6)

    def test_archive_exact_source_selection_and_version_rejection(self):
        graph,surface,section,key,step = fixture()
        built = graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file = Path(loc,'surface-guide.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),INDEPENDENT_GUIDE_ARCHIVE)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.features[-1],step)
            self.assertEqual(loaded.deletion_order(surface.id),[surface,step])
            self.assertAlmostEqual(loaded.latest_solid.volume,built.latest_solid.volume,places=7)
            with ZipFile(file) as old:
                entries = {name:old.read(name) for name in old.namelist()}
            m = json.loads(entries['manifest.json'])
            m['version'] = INDEPENDENT_GUIDE_ARCHIVE-1
            entries['manifest.json'] = json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'independent Sweep guide archive'):
                load_snapshot(file,include_feature_graph=True)

    def test_choices_exclude_hidden_except_exact_saved_selection(self):
        graph,surface,section,key,step = fixture()
        choice, = guide_choices(graph)
        self.assertEqual(choice.reference,step.parameters['guide_surface'])
        self.assertEqual(choice.name,surface.name)
        self.assertEqual(choice.face_number,1)
        self.assertTrue(choice.face.is_same(graph.results[surface.id].face))
        self.assertEqual(guide_choices(graph,[surface.id]),())
        saved, = guide_choices(graph,[surface.id],step.parameters['guide_surface'])
        self.assertEqual(saved,choice)
        blocked = graph.with_suppression([surface.id],True)
        self.assertEqual(guide_choices(blocked),())

    def test_witnessed_open_shell_member_identity_not_ordinal(self):
        face_a = cad.Face.make_rect(4,4,cad.Plane.XY)
        face_b = cad.Face.make_rect(4,4,cad.Plane.YZ)
        shell = cad.Shell([face_a,face_b])
        faces = tuple(shell.faces())
        a,b = faces
        body = SewnSurfaceBody(shell,(),(a,b),('member-a','member-b'))
        ref = surface_support_reference('shell',body,0)
        selection = {'kind':'surface','reference':ref}
        self.assertTrue(resolve_independent_guide(selection,body).is_same(a))
        reversed_owners = SewnSurfaceBody(shell,(),(b,a),('member-b','member-a'))
        self.assertTrue(resolve_independent_guide(selection,reversed_owners).is_same(a))
        ambiguous = SewnSurfaceBody(shell,(),(a,b),('member-a','member-a'))
        with self.assertRaises(ValueError):
            resolve_independent_guide(selection,ambiguous)
        with self.assertRaises(ValueError):
            resolve_independent_guide(selection,SurfaceBody(a))


class IndependentGuideViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    fixture = native_fixture.NativeGuideViewportTest.fixture

    def test_new_panel_surface_selection_without_stock_then_clear_and_cancel(self):
        graph,surface,section,key,step = fixture()
        manager = self.fixture(graph)
        baseline = graph.to_data()
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[key])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertFalse(dialog.surface_button.isEnabled())
        self.assertTrue(dialog.independent_surface.isEnabled())
        self.assertEqual(dialog.independent_surface.count(),2)
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        dialog.independent_surface.setCurrentIndex(1)
        self.assertEqual(dialog.guide_surface,step.parameters['guide_surface'])
        self.assertIsNotNone(dialog.guide_highlight)
        self.assertFalse(dialog.guide_highlight.GetPickable())
        self.assertTrue(dialog.certified_guide.isChecked())
        self.assertFalse(dialog.certified_guide.isEnabled())
        self.assertFalse(dialog.form.isRowVisible(dialog.interior_guide))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertEqual(dialog.edited_feature.parameters['guide_surface'],step.parameters['guide_surface'])
        dialog.clear_surface.click()
        self.assertIsNone(dialog.guide_surface)
        self.assertIsNone(dialog.guide_highlight)
        self.assertEqual(dialog.independent_surface.currentIndex(),0)
        self.assertEqual(dialog.path,[key])
        self.assertEqual(dialog.profile,(section.id,0))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.independent_surface.setCurrentIndex(1)
        dialog.reject()
        self.assertIsNone(dialog.guide_highlight)
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
        self.assertFalse(manager.graph_undo)

    def test_edit_hidden_saved_surface_has_exact_selection_and_no_other_hidden_members(self):
        graph,surface,section,key,step = fixture()
        built = graph.inserting(len(graph.features),[step])
        manager = self.fixture(built)
        dialog = SweepDialog(manager,feature=step,hidden_surface_ids=[surface.id])
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.independent_surface.currentIndex(),1)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.fraction.setValue(.8)
        self.assertAlmostEqual(dialog.result_shape.volume,math.pi*.45**2*4.8,places=6)
        self.assertEqual(dialog.edited_feature.parameters['guide_surface'],step.parameters['guide_surface'])
        dialog.reject()
        self.assertIs(manager.parametric_graph,built)

    def test_curved_surface_panel_default_interior_and_exact_invalid_draft(self):
        graph,surface,section,key,step = fixture(True)
        manager = self.fixture(graph)
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[key])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.independent_surface.setCurrentIndex(1)
        self.assertTrue(dialog.form.isRowVisible(dialog.interior_guide))
        self.assertTrue(dialog.interior_guide.isChecked())
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.interior_guide.setChecked(False)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        dialog.interior_guide.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertTrue(dialog.edited_feature.parameters[INTERIOR_GUIDE])
        dialog.reject()

    def test_visibility_change_keeps_only_explicit_hidden_selection_then_clear(self):
        graph,surface,section,key,step = fixture()
        manager = self.fixture(graph)
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[key])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.update_surface_visibility([surface.id])
        self.assertEqual(dialog.independent_surface.count(),1)
        self.assertTrue(dialog.independent_surface.isHidden())
        dialog.update_surface_visibility([])
        self.assertEqual(dialog.independent_surface.count(),2)
        dialog.independent_surface.setCurrentIndex(1)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.update_surface_visibility([surface.id])
        self.assertEqual(dialog.independent_surface.count(),2)
        self.assertEqual(dialog.independent_surface.currentIndex(),1)
        self.assertEqual(dialog.guide_surface,step.parameters['guide_surface'])
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.clear_surface.click()
        self.assertEqual(dialog.independent_surface.count(),1)
        self.assertTrue(dialog.independent_surface.isHidden())
        self.assertIsNone(dialog.guide_highlight)
        dialog.reject()

    def test_large_visible_surface_set_never_blocks_regular_sweep(self):
        graph,surface,section,key,step=fixture()
        manager=self.fixture(graph)
        with patch('UI.model.sweep_surface_guide.MAX_GUIDE_CHOICES',0):
            with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[key])):
                dialog=SweepDialog(manager)
            self.addCleanup(dispose_viewport_test_widget,dialog)
            self.assertIn('256 visible surface faces',dialog.independent_surface.toolTip())
            self.assertEqual(dialog.independent_surface.count(),1)
            self.assertFalse(dialog.independent_surface.isEnabled())
            self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
            dialog.update_surface_visibility([surface.id])
            self.assertIsNone(dialog.surface_choice_error)
            self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
            dialog.reject()

    def test_hidden_surface_excluded_in_new_panel(self):
        graph,surface,section,key,step = fixture()
        manager = self.fixture(graph)
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[key])):
            dialog = SweepDialog(manager,hidden_surface_ids=[surface.id])
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.independent_surface.count(),1)
        self.assertTrue(dialog.independent_surface.isHidden())
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
