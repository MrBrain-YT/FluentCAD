"""Explicitly refresh existing assembly references in the same source edit."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

import test_external_component_edit as fixture
from test_assembly_context import point, source_graph
from test_assembly_context_circle import assembly
from test_external_component_reference import box, save
from UI.main.external_edit_in_place import ExternalInPlaceDialog
from UI.main.shell_language import ShellLanguage
from UI.model.assembly_context import begin_context
from UI.model.external_edit_in_place import begin_external_edit, save_reviewed_source
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot


def context_setup(path):
    graph, key, _, circle = assembly(path)
    mark = point((37.,-3.,15.))
    graph = graph.inserting(1,[mark])
    session = begin_context(graph,key,path)
    initial = session.stage_many((circle.id,mark.id))
    save_reviewed_source(session,initial)
    return initial.graph,key,circle,mark,initial.reference_ids


def circle_radius(graph, identity):
    return projectable_sketch_curves(graph.results[identity])[0][1].radius


class RefreshContextInPlaceModelTest(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()),'Exact source part.fcad')
        save(self.path,FeatureGraph([box('Child stock',(2.,4.,6.))]))
        self.graph,self.key,self.circle,self.mark,self.refs = context_setup(self.path)

    def test_refresh_and_resize_commit_once_with_same_reference_ids_and_one_history_entry(self):
        before = source_graph(self.path)
        _,_,_,old_history = load_snapshot(self.path,include_graph_history=True)
        original = self.path.read_bytes()
        self.graph.set_parameters({**self.graph.parameters,'r':'12 mm'})
        edit = begin_external_edit(self.graph,self.key,self.path)
        self.assertEqual(tuple(edit.refresh_context_references()),(self.circle.id,self.mark.id))
        candidate = edit.stage((5.,4.,6.),refresh_context=True)
        self.assertTrue(candidate.refreshed_context)
        self.assertEqual(candidate.reference_ids,self.refs)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertAlmostEqual(candidate.revision.volume,120.)
        save_reviewed_source(edit,candidate)
        _,_,_,after,h = load_snapshot(self.path,include_feature_graph=True,include_graph_history=True)
        self.assertEqual(h['undo'],[*old_history['undo'],before.to_data()])
        self.assertAlmostEqual(circle_radius(before,self.refs[0]),7.)
        self.assertAlmostEqual(circle_radius(after,self.refs[0]),12.)
        self.assertEqual(after.feature_step(self.refs[1]),before.feature_step(self.refs[1]))
        self.assertEqual(after.body_names[after.latest_solid_id],before.body_names[before.latest_solid_id])
        current = begin_external_edit(candidate.graph,self.key,self.path)
        self.assertIsNone(current.stage(current.dimensions,refresh_context=True))

    def test_stale_assembly_anchor_blocks_combined_refresh_but_not_independent_size_edit(self):
        current = self.graph.with_suppression([self.circle.id],True)
        edit = begin_external_edit(current,self.key,self.path)
        self.assertFalse(edit.refresh_context_references())
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'missing or unsupported'):
            edit.stage((5.,4.,6.),refresh_context=True)
        with self.assertRaisesRegex(ValueError,'without substituting'):
            edit.stage(edit.dimensions,anchors=(self.mark.id,),refresh_context=True)
        self.assertEqual(self.path.read_bytes(),original)
        candidate = edit.stage((5.,4.,6.))
        self.assertFalse(candidate.refreshed_context)
        self.assertEqual(candidate.reference_ids,())
        save_reviewed_source(edit,candidate)
        self.assertAlmostEqual(circle_radius(source_graph(self.path),self.refs[0]),7.)


class RefreshContextInPlaceNativeTest(TestCase):
    setUpClass = classmethod(fixture.NativeExternalEditTest.setUpClass.__func__)

    def setUp(self):
        fixture.NativeExternalEditTest.setUp(self)
        fixture.install_viewport_review_host(self.owner)
        self.graph,self.key,_,_,self.refs = context_setup(self.source)
        self.graph.set_parameters({**self.graph.parameters,'r':'9 mm'})
        self.occurrence = self.graph.feature_step(self.key).parameters['occurrence']
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.owner.documents.documents = []
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'

    def test_native_dialog_refresh_is_explicit_and_cancel_keeps_both_edits_off_disk(self):
        original = self.source.read_bytes()

        def run(accept):
            evidence = []

            def decide():
                dialog = self.owner.panel_inputs.active_dialog
                if not isinstance(dialog,ExternalInPlaceDialog):
                    if dialog is not None:
                        dialog.reject()
                    return
                try:
                    self.assertTrue(dialog.refresh_reference_mode)
                    self.assertFalse(dialog.reference_group.isChecked())
                    self.assertEqual(dialog.reference_group.title(),'Обновить сохранённые ссылочные объекты')
                    self.assertEqual(dialog.reference_list.count(),2)
                    dialog.inputs[0].setValue(3.)
                    dialog._preview()
                    self.assertFalse(dialog.candidate.refreshed_context)
                    dialog.reference_group.setChecked(True)
                    self.assertFalse(dialog.save.isEnabled())
                    dialog._preview()
                    self.assertTrue(dialog.candidate.refreshed_context)
                    self.assertEqual(dialog.candidate.reference_ids,self.refs)
                    self.assertIn('Ссылок для обновления вместе с правкой: 2',dialog.message.text())
                    self.assertEqual(self.source.read_bytes(),original)
                    actor = self.manager.plotter.actors[dialog.preview.reference_curves]
                    self.assertFalse(actor.GetPickable())
                    evidence.append(True)
                    if accept:
                        dialog.save.click()
                        return
                except Exception as exc:
                    evidence.append(exc)
                dialog.reject()

            timer = QtCore.QTimer(singleShot=True)
            timer.timeout.connect(decide)
            timer.start(0)
            try:
                with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(self.source),'')):
                    result = self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}')
            finally:
                timer.stop()
            if evidence and isinstance(evidence[0],Exception):
                raise evidence[0]
            self.assertEqual(evidence,[True])
            return result

        self.assertFalse(run(False))
        self.assertEqual(self.source.read_bytes(),original)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(run(True))
        reopened = source_graph(self.source)
        self.assertAlmostEqual(reopened.latest_solid.volume,72.)
        self.assertAlmostEqual(circle_radius(reopened,self.refs[0]),9.)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(circle_radius(source_graph(self.source),self.refs[0]),9.)
