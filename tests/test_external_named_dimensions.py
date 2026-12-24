"""Edit only independently owned named dimensions without flattening expressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

import test_external_component_edit as fixture
from test_assembly_context import point
from test_external_component_reference import box, save
from UI.main.external_edit_in_place import ExternalInPlaceDialog
from UI.main.shell_language import ShellLanguage
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import SourceChanged, begin_external_edit, save_reviewed_source
from UI.model.feature_graph import FeatureGraph
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.snapshot import load_snapshot, save_snapshot


def part(dimensions=('length',5.,'height'), params=None):
    stock = box('Reviewed source stock',dimensions,(1.,2.,3.))
    source = FeatureGraph([stock],params if params is not None else ParameterExpressions(
        {'length':'1 in','height':7.,'unrelated':'2 cm'},
        {'length':{'comment':'Fixture rail length','favorite':True}}))
    return source.edit_body_material([0],{'name':'Steel','density_kg_m3':7850})


def assembly(path):
    root = FeatureGraph([box('Unrelated neighbor',(4.,5.,6.),(70.,0.,0.)),point((5.,7.,9.))])
    return prepare_external_insert(root,read_external_revision(path),(10.,20.,30.),(45.,15.,-32.))


class NamedDimensionModelTest(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()),'Reviewed part.fcad')

    def write(self, source):
        save_snapshot(self.path,source.latest_solid,[],[],feature_graph=source,units='cm')
        parent, key = assembly(self.path)
        return parent,key,begin_external_edit(parent,key,self.path)

    def test_named_and_literal_dimensions_change_together_without_losing_source_links(self):
        source = part()
        parent,key,editor = self.write(source)
        original = self.path.read_bytes()
        self.assertEqual(editor.units,'cm')
        self.assertEqual(editor.dimensions,(25.4,5.,7.))
        self.assertIsNone(editor.stage(editor.dimensions))
        candidate = editor.stage((50.8,6.,8.))
        self.assertAlmostEqual(candidate.revision.volume,50.8*6*8)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertTrue(candidate.graph.latest_solid.solids()[0].is_same(parent.latest_solid.solids()[0]))
        self.assertEqual(candidate.graph.body_names[key],parent.body_names[key])
        save_reviewed_source(editor,candidate)
        _,_,_,new,history = load_snapshot(self.path,include_feature_graph=True,include_graph_history=True)
        self.assertEqual(new.features[0].parameters['dimensions'],['length',6.,'height'])
        self.assertEqual(dict(new.parameters),{'length':'2 in','height':8.,'unrelated':'2 cm'})
        self.assertEqual(new.to_data()['parameter_annotations'],source.to_data()['parameter_annotations'])
        self.assertEqual(new.body_material(0),source.body_material(0))
        self.assertEqual(history['undo'],[source.to_data()])
        self.assertEqual(history['redo'],[])

    def test_non_writable_formula_shared_slot_and_dependent_parameter_are_refused(self):
        for dimensions, params, error in (
            (('length',5.,7.),{'length':'base*2','base':8.},'not a formula'),
            (('length','length',7.),{'length':'2 cm'},'independent named'),
            (('length',5.,7.),{'length':8.,'other':'length+3'},'also used'),
            (('length+2',5.,7.),{'length':8.},'independent named'),
        ):
            with self.subTest(dimensions=dimensions,params=params):
                source = part(dimensions,params)
                save(self.path,source)
                parent,key = assembly(self.path)
                original = self.path.read_bytes()
                with self.assertRaisesRegex(ValueError,error):
                    begin_external_edit(parent,key,self.path)
                self.assertEqual(self.path.read_bytes(),original)

    def test_parameter_and_reference_selection_still_form_one_revision_and_stale_save_refuses_both(self):
        source = part()
        parent,key,editor = self.write(source)
        witness = next(iter(editor.available_context_references()))
        candidate = editor.stage((50.8,5.,7.),anchors=(witness,))
        self.assertEqual(len(candidate.reference_ids),1)
        save_reviewed_source(editor,candidate)
        _,_,_,current,history = load_snapshot(self.path,include_feature_graph=True,include_graph_history=True)
        self.assertEqual(history['undo'],[source.to_data()])
        self.assertEqual(current.parameters['length'],'2 in')
        self.assertIn(candidate.reference_ids[0],current.results)
        review = begin_external_edit(candidate.graph,key,self.path)
        next_candidate = review.stage((25.4,5.,7.))
        replacement = part((12.,10.,15.),{})
        save(self.path,replacement)
        verified_disk = self.path.read_bytes()
        with self.assertRaises(SourceChanged):
            save_reviewed_source(review,next_candidate)
        self.assertEqual(self.path.read_bytes(),verified_disk)


class NamedDimensionNativeTest(TestCase):
    setUpClass = classmethod(fixture.NativeExternalEditTest.setUpClass.__func__)
    action_names = fixture.NativeExternalEditTest.action_names

    def setUp(self):
        fixture.NativeExternalEditTest.setUp(self)
        fixture.install_viewport_review_host(self.owner)
        self.document = part()
        save_snapshot(self.source,self.document.latest_solid,[],[],feature_graph=self.document,units='cm')
        self.graph,self.key = assembly(self.source)
        self.occurrence = self.graph.feature_step(self.key).parameters['occurrence']
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.owner.documents.documents = []
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'

    def apply(self, accept):
        observations, errors = [], []
        original = self.source.read_bytes()

        def interact():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog,ExternalInPlaceDialog):
                if dialog is not None:
                    dialog.reject()
                return
            try:
                self.assertAlmostEqual(dialog.inputs[0].value(),2.54)
                self.assertTrue(any('параметр length' in label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
                self.assertTrue(any('не разрывая связи' in label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
                dialog.inputs[0].setValue(5.08)
                dialog._preview()
                observations.append(dialog.save.isEnabled())
                self.assertEqual(self.source.read_bytes(),original)
                if accept and dialog.save.isEnabled():
                    dialog.save.click()
                    return
            except Exception as exc:
                errors.append(exc)
            dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(interact)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(self.source),'')):
                result = self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}')
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        self.assertEqual(observations,[True],self.owner.report_status.call_args_list)
        return result

    def test_localized_panel_preview_cancel_and_combined_save_without_replacing_formula(self):
        baseline = self.source.read_bytes()
        self.assertFalse(self.apply(False))
        self.assertEqual(self.source.read_bytes(),baseline)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.apply(True))
        reopened = load_snapshot(self.source,include_feature_graph=True)[-1]
        self.assertEqual(reopened.features[0].parameters['dimensions'],['length',5.,'height'])
        self.assertEqual(reopened.parameters['length'],'2 in')
        self.assertAlmostEqual(reopened.latest_solid.volume,50.8*5*7.)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())
        self.assertFalse(self.manager.undo_solid())
