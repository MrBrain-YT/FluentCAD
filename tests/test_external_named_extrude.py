"""Independent named Extrude depths remain parameters in a single source edit."""
from dataclasses import replace
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

import test_external_component_edit as fixture
from test_external_in_place import prism_source
from test_external_named_dimensions import assembly
from test_external_component_reference import save
from UI.main.external_edit_in_place import ExternalInPlaceDialog
from UI.main.shell_language import ShellLanguage
from UI.model.external_edit_in_place import begin_external_edit, save_reviewed_source
from UI.model.snapshot import load_snapshot, save_snapshot


class NamedExtrudeModelTest(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()), 'Extruded source.fcad')

    def prepare(self, source):
        save(self.path,source)
        parent,key = assembly(self.path)
        return begin_external_edit(parent,key,self.path)

    def test_independent_named_second_side_preserves_first_side_profile_and_material(self):
        initial, sketch, extrusion = prism_source(4.,opposite='depth')
        initial.set_parameters({'depth':'1 cm','untouched':17.})
        editor = self.prepare(initial)
        self.assertEqual(editor.dimensions,(4.,10.))
        original = self.path.read_bytes()
        revised = editor.stage((4.,15.))
        self.assertAlmostEqual(revised.revision.volume,(48.-pi)*19.)
        self.assertEqual(self.path.read_bytes(),original)
        save_reviewed_source(editor,revised)
        _,_,_,opened,history = load_snapshot(self.path,include_feature_graph=True,include_graph_history=True)
        self.assertEqual(history['undo'],[initial.to_data()])
        self.assertEqual(opened.feature_step(sketch.id),sketch)
        self.assertEqual(opened.feature_step(extrusion.id),extrusion)
        self.assertEqual(opened.parameters,{'depth':'1.5 cm','untouched':17.})
        self.assertEqual(opened.body_material(0),initial.body_material(0))
        self.assertAlmostEqual(opened.latest_solid.bounding_box().max.Z,initial.latest_solid.bounding_box().max.Z)
        self.assertAlmostEqual(opened.latest_solid.bounding_box().min.Z,initial.latest_solid.bounding_box().min.Z-5.)

    def test_both_independent_sides_and_symmetric_total_update_the_corresponding_parameters(self):
        for symmetric in (False,True):
            with self.subTest(symmetric=symmetric):
                initial, _, extrusion = prism_source('depth',symmetric=symmetric,measurement='whole' if symmetric else 'half',
                                                      opposite=None if symmetric else 'back', parameters={'depth':4.,'back':'5 mm'})
                initial.set_parameters({'depth':4.} if symmetric else {'depth':4.,'back':'5 mm'})
                editor = self.prepare(initial)
                revised = editor.stage((8.,) if symmetric else (8.,12.))
                self.assertAlmostEqual(revised.revision.volume,(48.-pi)*(8. if symmetric else 20.))
                save_reviewed_source(editor,revised)
                opened = load_snapshot(self.path,include_feature_graph=True)[-1]
                self.assertEqual(opened.feature_step(extrusion.id),extrusion)
                self.assertEqual(opened.parameters,{'depth':8.} if symmetric else {'depth':8.,'back':'12 mm'})

    def test_same_named_depth_cannot_control_the_profile_support_or_both_sides(self):
        initial, sketch, _ = prism_source('depth',hole=True)
        for feature in ('sketch','plane'):
            if feature == 'sketch':
                changed = replace(sketch,parameters={**sketch.parameters,'points':{
                    **sketch.parameters['points'],'a':['-depth',-3.], 'd':['-depth',3.],
                }})
            else:
                plane = initial.feature_step(sketch.input_id)
                changed = replace(plane,parameters={'origin':[0.,0.,'depth']})
            with self.subTest(control=feature), self.assertRaisesRegex(ValueError,'also controls'):
                self.prepare(initial.replacing(changed))
        same,_,_ = prism_source('depth',opposite='depth')
        with self.assertRaisesRegex(ValueError,'independent named'):
            self.prepare(same)


class NamedExtrudeNativeTest(TestCase):
    setUpClass = classmethod(fixture.NativeExternalEditTest.setUpClass.__func__)

    def setUp(self):
        fixture.NativeExternalEditTest.setUp(self)
        fixture.install_viewport_review_host(self.owner)
        self.source_graph,_,self.extrusion = prism_source(4.,opposite='depth')
        save_snapshot(self.source,self.source_graph.latest_solid,[],[],feature_graph=self.source_graph,units='cm')
        self.graph,self.key = assembly(self.source)
        self.occurrence = self.graph.feature_step(self.key).parameters['occurrence']
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.owner.documents.documents = []
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'

    def test_native_panel_shows_named_opposite_side_and_saves_only_that_parameter(self):
        baseline = self.source.read_bytes()
        preview = []

        def interact():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog,ExternalInPlaceDialog):
                if dialog is not None:
                    dialog.reject()
                return
            try:
                self.assertEqual(len(dialog.inputs),2)
                self.assertAlmostEqual(dialog.inputs[1].value(),.4)
                self.assertTrue(any('параметр depth' in label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
                dialog.inputs[1].setValue(.9)
                dialog._preview()
                self.assertTrue(dialog.save.isEnabled())
                self.assertEqual(self.source.read_bytes(),baseline)
                preview.append(dialog.candidate.dimensions)
                dialog.save.click()
                return
            except Exception as exc:
                preview.append(exc)
            dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(interact)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(self.source),'')):
                completed = self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}')
        finally:
            timer.stop()
        if preview and isinstance(preview[0],Exception):
            raise preview[0]
        self.assertTrue(completed,self.owner.report_status.call_args_list)
        self.assertEqual(preview,[(4.,9.)])
        opened = load_snapshot(self.source,include_feature_graph=True)[-1]
        self.assertEqual(opened.feature_step(self.extrusion.id),self.extrusion)
        self.assertEqual(opened.parameters['depth'],9.)
        self.assertAlmostEqual(opened.latest_solid.volume,(48.-pi)*13.)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())
