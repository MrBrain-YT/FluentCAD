"""Partial external replacement only replays independently witnessed stock changes."""
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

import test_external_compatible_replacement as fixture
import test_external_component_edit as dialog_fixture
from UI.main.external_component_commands import ExternalRevisionDialog
from UI.main.shell_language import ShellLanguage
from UI.model.external_component import external_member_ids, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot
from test_external_component_reference import save


def changed_source(case, *, retain=True):
    altered = case.part_graph('a','d')
    first, second = altered.features
    altered = altered.replacing(replace(first,parameters={**first.parameters,'dimensions':[2.,4.,8.]}))
    if not retain:
        altered = altered.replacing(replace(second,parameters={**second.parameters,'dimensions':[3.,4.,10.]}))
    return case.pin('Partially changed independent source.fcad',altered)


def extended_assembly(case):
    base = case.original_assembly
    move = Feature.create('Translate only the original assembly stock', 'move',{
        'translation': [0.,3.,1.], 'rotation':[0.,0.,0.], 'pivot':[50.,0.,0.], 'copy':False,
        'body_targets':[case.ids[0]],
    },base.latest_solid_id)
    plane = Feature.create('Static world reference', 'datum_plane',{
        'origin':[12.,-4.,1.],'x_dir':[1.,2.,0.],'normal':[0.,0.,1.],
    })
    return base.inserting(len(base.features),[move,plane])


class ExternalPartialStockSuffixTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_partial_replacement_replays_two_moves_and_two_literal_datums_and_loads_offline(self):
        case = self.parts
        before = extended_assembly(case)
        snapshot = before.to_data()
        revision = changed_source(case)
        result = prepare_external_replacement(before,case.key,revision)
        self.assertEqual(before.to_data(),snapshot)
        self.assertEqual(result.features[-4:],before.features[-4:])
        self.assertEqual(result.latest_solid_id,before.latest_solid_id)
        self.assertEqual(result.blocked,before.blocked)
        self.assertEqual(result.link_issues,before.link_issues)
        self.assertEqual(result.measurements,before.measurements)
        self.assertEqual(result.reviewed_touched,before.reviewed_touched)
        stable,minted = external_member_ids(result.feature_step(case.key))
        self.assertEqual(stable,case.ids[2])
        self.assertNotIn(minted,case.ids)
        ending = result.latest_solid_id
        for key in (case.key,case.move.id,ending):
            with self.subTest(key=key):
                original = {name:body for name,body in zip(before.body_names[key],before.results[key].solids(),strict=True)}
                updated = {name:body for name,body in zip(result.body_names[key],result.results[key].solids(),strict=True)}
                self.assertEqual(tuple(updated),(case.ids[0],stable,minted))
                for label in (case.ids[0],stable):
                    self.assertEqual(encode_body(original[label]),encode_body(updated[label]))
                self.assertAlmostEqual(updated[minted].volume,64.)
        plan = independent_suffix(before,before.feature_step(case.key))
        self.assertIsNotNone(plan)
        self.assertFalse(verify_suffix(before,result,before.feature_step(case.key),plan,{minted}))
        for datum in (item for item in before.features[-4:] if item.kind=='datum_plane'):
            self.assertEqual(before.results[datum.id].location,result.results[datum.id].location)
        self.assertAlmostEqual(result.latest_solid.solids()[0].center().X,54.)
        self.assertAlmostEqual(result.latest_solid.solids()[0].center().Y,3.)
        self.assertAlmostEqual(result.latest_solid.solids()[0].center().Z,1.)
        self.assertEqual(result.body_material(1)['name'],'Copper')
        path = case.directory / 'Assembled exact stock.fcad'
        save(path,result,{'undo':[snapshot],'redo':[]})
        (case.directory / revision.basename).unlink()
        reopened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),result.to_data())
        self.assertEqual(reopened.body_names[ending],(case.ids[0],stable,minted))
        self.assertEqual(reopened.body_material(1)['name'],'Copper')

    def test_formula_projection_suppressed_steps_and_replacement_with_no_match_refuse(self):
        case = self.parts
        assembly = extended_assembly(case)
        candidate = changed_source(case)
        suffix = assembly.features[-4:]
        formula = assembly.replacing(replace(suffix[0],parameters={
            **suffix[0].parameters,'translation':['4 mm',0.,0.],
        }))
        suppressed = assembly.with_suppression([suffix[1].id],True)
        datum = suffix[1]
        latest = assembly.latest_solid_id
        names = assembly.body_names[latest]
        shape = assembly.results[latest]
        owned = assembly.solid_id_at(len(assembly.features))
        self.assertEqual(owned,latest)
        edge_index = next(i for i,edge in enumerate(shape.edges())
                          if (edge.center().Y > 26. and abs(edge.tangent_at(.5).Z) < .1))
        link,_ = make_sketch_link('include','edge',latest,shape,edge_index,names,assembly.results[datum.id])
        projection = Feature.create('Linked dependent sketch','planar_sketch',{'entities':[],'links':[link]},datum.id)
        dependent = assembly.inserting(len(assembly.features),[projection])
        self.assertNotIn(projection.id,dependent.link_issues)
        self.assertIn(projection.id,dependent.results)
        for graph,revision in ((formula,candidate),(suppressed,candidate),(dependent,candidate),
                               (assembly,changed_source(case,retain=False))):
            with self.subTest(revision=revision.source,graph=graph.features[-1].kind):
                before = graph.to_data()
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(graph,case.key,revision)
                self.assertEqual(graph.to_data(),before)

    def test_russian_native_review_reports_retained_later_steps_and_undoes_one_change(self):
        case = self.parts
        old = extended_assembly(case)
        self._check_russian_replacement_review(old, 4)

    def test_russian_native_review_preserves_live_straight_projection(self):
        from test_external_retained_projection import projected_edges

        case = self.parts
        before = extended_assembly(case)
        step = projected_edges(before, [case.ids[2]])
        old = before.inserting(len(before.features), [step])
        applied = self._check_russian_replacement_review(old, 5)
        self.assertEqual(applied.feature_step(step.id), old.feature_step(step.id))
        self.assertFalse(applied.link_issues)
        self.assertEqual(len(applied.results[step.id].linked_edges), 1)

    def test_russian_native_review_preserves_face_projection_and_separate_pad(self):
        from test_external_retained_face_pad import projected_pad

        old, sketch, pad = projected_pad(self.parts)
        applied = self._check_russian_replacement_review(old, 7)
        self.assertEqual(applied.feature_step(sketch.id), old.feature_step(sketch.id))
        self.assertEqual(applied.latest_solid_id, pad.id)
        self.assertEqual(applied.body_names[pad.id][-1], old.body_names[pad.id][-1])
        self.assertAlmostEqual(applied.results[pad.id].solids()[-1].volume, 24.)

    def test_russian_native_review_does_not_require_dummy_stock_or_move(self):
        from test_external_retained_projection import projected_edges
        from UI.model.external_component import prepare_external_insert
        from UI.model.feature_graph import FeatureGraph

        graph,key = prepare_external_insert(FeatureGraph([]),self.parts.old,(0,30,0),(0,0,90))
        datum = Feature.create('Independent later datum','datum_plane',{'origin':[12.,-4.,1.]})
        graph = graph.inserting(len(graph.features),[datum])
        step = projected_edges(graph,[graph.body_names[key][-1]],local_frame=True)
        old = graph.inserting(len(graph.features),[step])
        applied = self._check_russian_replacement_review(old,2,key=key)
        self.assertEqual(applied.feature_step(step.id),old.feature_step(step.id))
        self.assertEqual(len(applied.results[step.id].linked_edges),1)
        self.assertFalse(applied.link_issues)

    def _check_russian_replacement_review(self, old, retained_steps, *, key=None, revision=None, offset_caption=None, preserved_count=1):
        case = self.parts
        revision = changed_source(case) if revision is None else revision
        file = Path(case.directory,revision.basename)
        initial = file.read_bytes()
        dialog_fixture.NativeExternalEditTest.setUpClass()
        session = dialog_fixture.NativeExternalEditTest()
        self.addCleanup(session.doCleanups)
        session.setUp()
        view,manager = session.owner,session.manager
        dialog_fixture.install_viewport_review_host(view)
        view.shell_language = ShellLanguage(view)
        view.shell_language.locale = 'Russian'
        manager.install_parametric_graph(old,reset_history=True)
        occurrence = old.feature_step(case.key if key is None else key).parameters['occurrence']
        candidate = []

        def run(approve):
            errors=[]

            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog,ExternalRevisionDialog)
                    kept=dialog.findChild(QtWidgets.QLabel,'externalReplacementRetainedSteps')
                    self.assertIsNotNone(kept)
                    self.assertEqual(kept.text(), f'Сохранено последующих операций в истории: {retained_steps}')
                    label=dialog.findChild(QtWidgets.QLabel,'externalReplacementPreservedIdentities')
                    self.assertEqual(label.text(),f'Сохранено точных идентификаторов тел: {preserved_count}')
                    if offset_caption is not None:
                        offsets=dialog.findChild(QtWidgets.QLabel,'externalReplacementRetainedOffsets')
                        self.assertIsNotNone(offsets)
                        self.assertEqual(offsets.text(),offset_caption)
                        self.assertEqual(offsets.textFormat(),QtCore.Qt.PlainText)
                    self.assertIs(manager.parametric_graph,old)
                    dialog.preview_button.click()
                    self.assertIsNotNone(dialog.candidate)
                    candidate.append(dialog.candidate)
                    if approve:
                        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0,drive)
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(file),'')):
                applied=view.run_browser_command(f'external_component:replace:{occurrence}')
            if errors:
                raise errors[0]
            return applied

        self.assertFalse(run(False))
        self.assertFalse(manager.graph_undo)
        self.assertTrue(run(True),view.report_status.call_args)
        self.assertIs(manager.parametric_graph,candidate[1])
        self.assertFalse('external-component-revision-preview' in manager.plotter.actors)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertEqual(file.read_bytes(),initial)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),old.to_data())
        return candidate[1]
