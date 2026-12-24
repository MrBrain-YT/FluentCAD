"""Choose assembly Reference Objects during the same reviewed source edit."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.external_edit_in_place import ExternalInPlaceDialog
from UI.main.shell_language import ShellLanguage
from UI.model.assembly_context import CONTEXT_CIRCLE_METHOD, CONTEXT_POINT_METHOD
from UI.model.external_component import read_external_revision
from UI.model.external_edit_in_place import SourceChanged, begin_external_edit, save_reviewed_source
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot
from test_assembly_context import point, source_graph
from test_assembly_context_circle import assembly
import test_external_component_edit as viewport_fixture
from test_external_component_reference import box, save
from UI.model.feature_graph import FeatureGraph


class InPlaceReferencesModelTest(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()),'Fixture stock.fcad')
        self.original = FeatureGraph([box('Stock',(2.,4.,6.))]).edit_body_material(
            [0],{'name':'Steel','density_kg_m3':7850})
        save(self.path,self.original)
        parent, self.key, self.frame, self.circle = assembly(self.path)
        self.point = point((8., -4., 11.))
        self.parent = parent.inserting(1, [self.point])
        self.edit = begin_external_edit(self.parent,self.key,self.path)
        self.witness = self.path.read_bytes()

    def test_combined_resize_and_references_uses_one_source_history_step(self):
        anchors = (self.circle.id, self.point.id)
        candidate = self.edit.stage((9.,4.,6.), anchors=anchors)
        self.assertEqual(self.path.read_bytes(), self.witness)
        self.assertEqual(candidate.dimensions,(9.,4.,6.))
        self.assertAlmostEqual(candidate.revision.volume,216.)
        self.assertEqual(candidate.graph.body_names[self.key], self.parent.body_names[self.key])
        self.assertTrue(candidate.graph.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        save_reviewed_source(self.edit, candidate)
        _,_,_,reopened,history = load_snapshot(self.path,include_feature_graph=True,include_graph_history=True)
        self.assertEqual(history['undo'],[self.original.to_data()])
        self.assertEqual(history['redo'],[])
        self.assertEqual(reopened.body_material(0),self.original.body_material(0))
        circle_id, point_id = candidate.reference_ids
        self.assertEqual(reopened.feature_step(circle_id).parameters['method'],CONTEXT_CIRCLE_METHOD)
        self.assertEqual(reopened.feature_step(point_id).parameters['method'],CONTEXT_POINT_METHOD)
        _, native = projectable_sketch_curves(reopened.results[circle_id])[0]
        self.assertTrue(native.is_closed)
        self.assertAlmostEqual(native.radius,7.)
        self.assertEqual(read_external_revision(self.path).revision, candidate.revision.revision)

    def test_reference_only_selection_changes_the_pinned_revision_but_not_the_body(self):
        self.assertIsNone(self.edit.stage(self.edit.dimensions))
        candidate = self.edit.stage(self.edit.dimensions, anchors=(self.point.id,))
        self.assertEqual(candidate.revision.volume, self.original.latest_solid.volume)
        self.assertNotEqual(candidate.revision.revision, self.parent.feature_step(self.key).parameters['revision'])
        save_reviewed_source(self.edit,candidate)
        self.assertEqual(source_graph(self.path).features[0], self.original.features[0])
        edit = begin_external_edit(candidate.graph,self.key,self.path)
        self.assertFalse(edit.available_context_references())
        with self.assertRaisesRegex(ValueError,'Refresh Assembly Context'):
            edit.stage(edit.dimensions, anchors=(self.circle.id,))
        after_resize = edit.stage((3.,4.,6.))
        self.assertEqual(after_resize.reference_ids, ())
        self.assertAlmostEqual(after_resize.revision.volume, 72.)

    def test_unsupported_selection_or_conflicting_saved_source_never_partially_updates(self):
        for tokens in ((self.circle.id,'missing'),(self.point.id,self.point.id),[self.point.id]*9):
            with self.subTest(tokens=tokens),self.assertRaises(ValueError):
                self.edit.stage((9.,4.,6.), anchors=tokens)
            self.assertEqual(self.path.read_bytes(), self.witness)
        candidate = self.edit.stage((9.,4.,6.), anchors=(self.circle.id,))
        other = FeatureGraph([box('Unrelated local project revision', (1.,2.,3.))])
        save(self.path,other)
        other_data = self.path.read_bytes()
        with self.assertRaises(SourceChanged):
            save_reviewed_source(self.edit,candidate)
        self.assertEqual(self.path.read_bytes(),other_data)
        self.assertEqual(list(self.path.parent.glob('.fluentcad-edit-*.tmp')),[])
        self.assertAlmostEqual(self.parent.latest_solid.solids()[1].volume,48.)


class InPlaceReferencesNativeTest(TestCase):
    setUpClass = classmethod(viewport_fixture.NativeExternalEditTest.setUpClass.__func__)
    action_names = viewport_fixture.NativeExternalEditTest.action_names

    def setUp(self):
        viewport_fixture.NativeExternalEditTest.setUp(self)
        viewport_fixture.install_viewport_review_host(self.owner)
        parent, self.key, _, self.circle = assembly(self.source)
        self.point = point((8., -4., 11.))
        self.parent = parent.inserting(1,[self.point])
        self.occurrence = self.parent.feature_step(self.key).parameters['occurrence']
        self.manager.install_parametric_graph(self.parent,reset_history=True)
        self.owner.documents.documents = []
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'

    def run_workflow(self, *, accept, stale=False, resize=True):
        scene = self.manager.plotter
        evidence = []
        before = self.source.read_bytes()

        def interact():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog,ExternalInPlaceDialog):
                if dialog is not None:
                    dialog.reject()
                return
            try:
                items = {item.data(QtCore.Qt.ItemDataRole.UserRole):item
                         for row in range(dialog.reference_list.count()) if (item := dialog.reference_list.item(row))}
                initial = not dialog.reference_group.isChecked() and not dialog.save.isEnabled()
                dialog.reference_group.setChecked(True)
                for token in (self.circle.id,self.point.id):
                    items[token].setCheckState(QtCore.Qt.CheckState.Checked)
                if resize:
                    dialog.inputs[0].setValue(9.)
                dialog._preview()
                curve_actor = scene.actors['external-in-place-reference-curves']
                point_actor = scene.actors['external-in-place-reference-points']
                vertices = curve_actor.mapper.dataset.points.copy()
                dialog.show_context.setChecked(False)
                evidence.append({
                    'initial':initial, 'label':dialog.reference_group.title(), 'count':dialog.message.text(),
                    'nonpickable':not curve_actor.GetPickable() and not point_actor.GetPickable(),
                    'reference_visible':bool(curve_actor.GetVisibility()), 'vertices':vertices,
                    'closed':bool(np.linalg.norm(vertices[0]-vertices[-1]) < 1.e-7),
                    'unchanged':self.source.read_bytes() == before and self.manager.parametric_graph is self.parent,
                    'save':dialog.save.isEnabled(),
                })
                if stale:
                    self.source.write_bytes(self.version.read_bytes())
                if accept and dialog.save.isEnabled():
                    dialog.save.click()
                    return
            except Exception as exc:
                evidence.append(exc)
            dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(interact)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source),'')):
                result = self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}')
        finally:
            timer.stop()
        self.assertEqual(len(evidence),1,self.owner.report_status.call_args_list)
        if isinstance(evidence[0],Exception):
            raise evidence[0]
        witness = evidence[0]
        self.assertEqual(witness['label'],'Ссылочные объекты')
        self.assertIn('сохранения вместе с правкой: 2',witness['count'])
        for field in ('initial','nonpickable','reference_visible','closed','unchanged','save'):
            self.assertTrue(witness[field],field)
        self.assertEqual(len(witness['vertices']),49)
        self.assertFalse(any(name.startswith('external-in-place-') for name in scene.actors))
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        return result

    def test_dock_cancel_then_one_save_and_one_assembly_undo(self):
        before = self.source.read_bytes()
        self.assertFalse(self.run_workflow(accept=False))
        self.assertEqual(self.source.read_bytes(),before)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.run_workflow(accept=True))
        reopened = source_graph(self.source)
        self.assertAlmostEqual(reopened.latest_solid.volume,216.)
        by_anchor = {step.parameters['anchor']:step for step in reopened.features[-2:]}
        self.assertIsInstance(reopened.results[by_anchor[self.point.id].id],cad.Vector)
        self.assertEqual(by_anchor[self.circle.id].parameters['method'],CONTEXT_CIRCLE_METHOD)
        self.assertEqual(len(self.manager.graph_undo),1)
        saved = self.source.read_bytes()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.parent.to_data())
        self.assertEqual(self.source.read_bytes(),saved)

    def test_stale_preview_cannot_write_either_the_dimension_or_references(self):
        self.assertFalse(self.run_workflow(accept=True,stale=True))
        self.assertEqual(self.source.read_bytes(),self.version.read_bytes())
        self.assertIs(self.manager.parametric_graph,self.parent)
        self.assertFalse(self.manager.graph_undo)

    def test_reference_selection_alone_is_a_valid_panel_edit(self):
        self.assertTrue(self.run_workflow(accept=True,resize=False))
        revised = source_graph(self.source)
        self.assertAlmostEqual(revised.latest_solid.volume,48.)
        saved = {step.parameters['anchor']:step.parameters['method'] for step in revised.features[-2:]}
        self.assertEqual(saved,{self.circle.id:CONTEXT_CIRCLE_METHOD,self.point.id:CONTEXT_POINT_METHOD})

    def test_too_many_checked_rows_invalidate_old_preview_then_toggling_restores_size_only(self):
        extra = [point((float(i), 20., 2.)) for i in range(9)]
        self.parent = self.parent.inserting(1, extra)
        self.manager.install_parametric_graph(self.parent,reset_history=True)
        original = self.source.read_bytes()
        witness = []

        def interact():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog,ExternalInPlaceDialog):
                if dialog is not None:
                    dialog.reject()
                return
            try:
                dialog.inputs[0].setValue(6.)
                dialog._preview()
                witness.append((dialog.save.isEnabled(), dialog.candidate.reference_ids))
                dialog.reference_group.setChecked(True)
                for row in range(9):
                    dialog.reference_list.item(row).setCheckState(QtCore.Qt.CheckState.Checked)
                witness.append((dialog.save.isEnabled(),dialog.candidate is None))
                dialog._preview()
                witness.append((dialog.save.isEnabled(),dialog.candidate is None))
                dialog.reference_group.setChecked(False)
                dialog._preview()
                witness.append((dialog.save.isEnabled(),dialog.candidate.reference_ids))
            except Exception as exc:
                witness.append(exc)
            finally:
                dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(interact)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(self.source),'')):
                result = self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}')
        finally:
            timer.stop()
        self.assertFalse(result)
        self.assertEqual(witness,[(True,()),(False,True),(False,True),(True,())])
        self.assertEqual(self.source.read_bytes(),original)
        self.assertFalse(self.manager.graph_undo)
