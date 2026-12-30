"""Russian Form ribbon finish, visible solid identity and ordinary material panel."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.main.ribbon_group import RibbonGroup
from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND, _native_record
from test_form_box_solid_output import scene


class NativeFinishFormBoxSolidTest(TestCase):
    def test_finish_cancel_stale_apply_and_material_identity_with_earlier_stock_hidden(self):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        fixture = NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view = fixture.manager, fixture.view
        graph, stock, form = scene()
        metal = {'name': 'Медь формы', 'density_kg_m3': 8960., 'base_color': '#c8754a'}
        stock_material = {'name': 'Сталь исходного тела', 'density_kg_m3': 7850., 'base_color': '#789abc'}
        graph = graph.edit_body_material([1], metal).edit_body_material([0], stock_material)
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        browser = view.model_browser
        browser.set_object_visibility({('body', 0): False})
        self.assertTrue(view.enter_form_workspace())
        ribbon = view.tool_tabs_widgets['form']
        action, = [group.commands['form_box_solid_finish'] for group in ribbon.findChildren(RibbonGroup)
                   if 'form_box_solid_finish' in group.commands]
        self.assertEqual(action.text().replace('&', ''), 'Завершить форму как тело…')
        before = graph.to_data()
        names = [graph.body_names[stock.id][0], f'body:{form.id}']
        self.assertIs(manager.parametric_graph, graph)

        def visible_body_faces():
            actor = view.plotter.actors['main_part']
            self.assertTrue(actor.GetVisibility())
            self.assertTrue(actor.GetPickable())
            # Transient viewport gizmos may be rebuilt; no second pickable
            # solid may be added to represent the exact same CAD body.
            native_body_actors = []
            for name, entry in view.plotter.actors.items():
                if not entry.GetVisibility() or not entry.GetPickable():
                    continue
                mapper = getattr(entry, 'GetMapper', lambda: None)()
                mesh = mapper.GetInput() if mapper is not None else None
                if mesh is not None and mesh.GetCellData().GetArray('face_id') is not None:
                    native_body_actors.append(name)
            self.assertEqual(native_body_actors, ['main_part'])
            data = actor.GetMapper().GetInput().GetCellData().GetArray('face_id')
            ids = {int(data.GetTuple1(i)) for i in range(data.GetNumberOfTuples())}
            self.assertEqual(ids, set(manager.solid_body_face_ids(1)))
            self.assertFalse(ids.intersection(manager.solid_body_face_ids(0)))
            self.assertEqual(browser.hidden_bodies, {0})
            self.assertEqual(browser._current_body_ids(), names)
            return ids

        def drive_panel(drive, command):
            errors = []

            def callback():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, QtWidgets.QDialog)
                    drive(dialog)
                except BaseException as error:
                    errors.append(error)
                    if dialog is not None:
                        dialog.reject()

            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(callback)
            timer.start(0)
            try:
                result = command()
            finally:
                timer.stop()
            if errors:
                raise errors[0]
            return result

        for mode in ('cancel', 'stale', 'apply'):
            active_actor = view.plotter.actors['main_part']

            def review(dialog):
                self.assertEqual(dialog.objectName(), 'finishFormBoxSolidTool')
                self.assertEqual(dialog.findChild(QtWidgets.QLabel, 'finishFormBoxSolidSource').text(), form.name)
                summary = dialog.findChild(QtWidgets.QLabel, 'finishFormBoxSolidSummary').text()
                self.assertIn('Сплайновых граней: 6. Замкнутых швов: 12.', summary)
                notice = dialog.findChild(QtWidgets.QLabel, 'finishFormBoxSolidNotice')
                self.assertIn('Тело заменяется на месте.', notice.text())
                self.assertEqual(manager.parametric_graph.to_data(), before)
                self.assertEqual(manager.graph_undo, [])
                self.assertIs(view.plotter.actors['main_part'], active_actor)
                visible_body_faces()
                box = view.operation_panel.hosted_buttons[2]
                ok = box.button(QtWidgets.QDialogButtonBox.Ok)
                cancel = box.button(QtWidgets.QDialogButtonBox.Cancel)
                if mode == 'stale':
                    browser.set_object_visibility({('body', 1): False})
                    QtTest.QTest.mouseClick(ok, QtCore.Qt.LeftButton)
                    self.assertFalse(ok.isEnabled())
                    self.assertIn('Активная форма изменилась', notice.text())
                    browser.set_object_visibility({('body', 1): True})
                QtTest.QTest.mouseClick(ok if mode == 'apply' else cancel, QtCore.Qt.LeftButton)

            drive_panel(review, action.trigger)
            if mode != 'apply':
                self.assertIs(manager.parametric_graph, graph)
                self.assertEqual(manager.graph_undo, [])
                visible_body_faces()

        changed = manager.parametric_graph
        step = changed.features[-1]
        self.assertEqual(step.kind, FORM_BOX_SOLID_KIND)
        self.assertEqual(step.input_id, form.id)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(len(manager.current_part.solids()), 2)
        original = graph.results[form.id].solids()[1]
        ordinary = changed.results[step.id].solids()[1]
        self.assertEqual(_native_record(ordinary), _native_record(original))
        self.assertFalse(ordinary.wrapped.IsPartner(original.wrapped))
        face = min(visible_body_faces())
        manager.select_scene_target(('body', face), whole_body=True)
        self.assertEqual(manager.selected_body_index(), 1)
        self.assertEqual(view.selected_body_targets(), {1})

        def material(dialog):
            self.assertIsInstance(dialog, PhysicalMaterialDialog)
            self.assertEqual(dialog.windowTitle(), 'Физический материал')
            self.assertEqual(dialog.name.text(), metal['name'])
            self.assertEqual(float(dialog.density.text()), metal['density_kg_m3'])
            self.assertEqual(dialog.base_color.text().lower(), metal['base_color'])
            self.assertIsNone(dialog.findChild(QtWidgets.QLabel, 'materialIdentityReview'))
            dialog.reject()

        self.assertFalse(drive_panel(material, view.open_physical_material))
        self.assertIs(manager.parametric_graph, changed)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        visible_body_faces()
        self.assertEqual(len(manager.graph_undo), 0)
