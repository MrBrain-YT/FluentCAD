"""Actual local X11 material drag, with assignment through the hosted review."""

from unittest import TestCase

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import test_native_appearance_drag as drag_fixture
import test_material_identity_review as identity_fixture
from UI.main.material_component_drop import MaterialViewportTarget
from UI.main.material_library_dialog import MaterialLibraryDialog
from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.component_material import visible_component_at_body
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot


class NativePhysicalMaterialDragTest(TestCase):
    setUp = drag_fixture.NativeAppearanceDragTest.setUp
    top_faces = drag_fixture.NativeAppearanceDragTest.top_faces
    screen_face = drag_fixture.NativeAppearanceDragTest.screen_face
    screen_world = drag_fixture.NativeAppearanceDragTest.screen_world

    def reject_panel(self):
        if self.view.panel_inputs.active_dialog is not None:
            self.view.panel_inputs.active_dialog.reject()

    def _exercise(self, target, *, accept, expects_review=True, canvas=False, component=False,
                  expected_hover_faces=None, before_confirm=None):
        original = self.manager.parametric_graph
        accept_states = self.plotter.acceptDrops(), self.browser.viewport().acceptDrops()
        observations, hover, errors = [], [], []
        finished = False

        def start_drag():
            dialog = self.view.panel_inputs.active_dialog
            if not isinstance(dialog,MaterialLibraryDialog):
                self.reject_panel()
                return
            try:
                if component:
                    combo = dialog.viewport_drop_scope
                    self.assertIsNotNone(combo)
                    combo.setCurrentIndex(combo.findData('component'))
                dialog.search.setText('copper 8960')
                table = dialog.table
                self.assertEqual(table.topLevelItemCount(),1)
                row = table.topLevelItem(0)
                table.scrollToItem(row)
                position = table.visualItemRect(row).center()
                scroll = self.view.operation_scroll
                shown = table.viewport().mapTo(scroll.widget(),position)
                scroll.ensureVisible(shown.x(),shown.y(),0,30)
                self.app.processEvents()
                origin = table.viewport().mapToGlobal(table.visualItemRect(row).center())
                to = target()
                self.assertIs(self.app.widgetAt(origin), table.viewport())
                if canvas:
                    self.assertIs(self.app.widgetAt(to),self.plotter)
                else:
                    self.assertIs(self.app.widgetAt(to),self.browser.viewport())
                QtGui.QCursor.setPos(origin)
                QtTest.QTest.qWait(65)
                self.pointer.button(True)
                QtTest.QTest.qWait(75)

                def capture_hover():
                    actor = self.plotter.actors.get(MaterialViewportTarget.marker)
                    hover.append((actor is not None,actor is not None and not actor.GetPickable()))
                    if expected_hover_faces is not None and actor is not None:
                        try:
                            self.assertEqual(set(actor.mapper.dataset.cell_data['face_id']), set(expected_hover_faces))
                        except Exception as exc:
                            errors.append(exc)

                QtCore.QTimer.singleShot(40,lambda:QtGui.QCursor.setPos(origin+QtCore.QPoint(28,0)))
                QtCore.QTimer.singleShot(190,lambda:QtGui.QCursor.setPos(to))
                QtCore.QTimer.singleShot(320,lambda:QtGui.QCursor.setPos(to+QtCore.QPoint(2,1)))
                QtCore.QTimer.singleShot(440,capture_hover)
                QtCore.QTimer.singleShot(575,lambda:self.pointer.button(False))
                QtTest.QTest.qWait(720)
                if not expects_review and self.view.panel_inputs.active_dialog is dialog:
                    dialog.reject()
            except Exception as exc:
                errors.append(exc)
                self.reject_panel()

        def review():
            nonlocal finished
            dialog = self.view.panel_inputs.active_dialog
            if not isinstance(dialog,PhysicalMaterialDialog) or finished:
                return
            finished = True
            observations.append((dialog.name.text(),dialog.density.text(),
                                 [item.text() for item in dialog.findChildren(QtWidgets.QLabel)],
                                 self.manager.parametric_graph is original))
            if before_confirm is not None:
                before_confirm()
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok if accept else
                                  QtWidgets.QDialogButtonBox.StandardButton.Cancel).click()

        timer = QtCore.QTimer(interval=30)
        timer.timeout.connect(review)
        timeout = QtCore.QTimer(singleShot=True)
        timeout.timeout.connect(self.reject_panel)
        initial = QtCore.QTimer(singleShot=True)
        initial.timeout.connect(start_drag)
        timer.start()
        timeout.start(5000)
        initial.start(80)
        try:
            result = self.view.manage_materials()
        finally:
            initial.stop()
            timer.stop()
            timeout.stop()
        if errors:
            raise errors[0]
        self.assertEqual(result, accept and expects_review and before_confirm is None)
        self.assertEqual(len(observations),int(expects_review))
        self.assertEqual(hover,[(canvas and expects_review,canvas and expects_review)])
        self.assertEqual((self.plotter.acceptDrops(),self.browser.viewport().acceptDrops()),accept_states)
        self.assertNotIn(MaterialViewportTarget.marker,self.plotter.actors)
        self.assertFalse(self.pointer.pressed)
        if observations:
            label,density,_,untouched = observations[0]
            self.assertEqual(label,'Copper (element)')
            self.assertEqual(float(density),8960.)
            self.assertTrue(untouched)
        return observations[0][2] if observations else []

    def test_visible_canvas_drop_applies_only_the_hovered_body_after_explicit_review(self):
        target = self.top_faces()[0]
        self._exercise(lambda:self.screen_face(target),accept=False,canvas=True)
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())
        self.assertFalse(self.manager.graph_undo)
        self._exercise(lambda:self.screen_face(target),accept=True,canvas=True)
        modified = self.manager.parametric_graph
        self.assertEqual(modified.body_material(0)['density_kg_m3'],8960.)
        self.assertIsNone(modified.body_material(1))
        self.assertEqual(len(self.manager.graph_undo),1)
        path = self.folder/'Copper assigned.fcad'
        save_snapshot(path,modified.latest_solid,[],[],feature_graph=modified)
        reopened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.body_material(0),modified.body_material(0))
        self.assertIsNone(reopened.body_material(1))
        self.assertTrue(self.manager.undo_solid())
        self.assertIsNone(self.manager.parametric_graph.body_material(0))

    def test_hidden_canvas_body_does_not_inherit_a_preset_or_fall_back_to_another_body(self):
        target = self.top_faces()[0]
        self.browser.set_object_visibility({('body',0):False})
        self.assertIn(0,self.browser.hidden_bodies)
        self._exercise(lambda:self.screen_face(target),accept=False,expects_review=False,canvas=True)
        self.assertIs(self.manager.parametric_graph,self.graph)
        self.assertIsNone(self.graph.body_material(0))
        self.assertIsNone(self.graph.body_material(1))

    def test_real_browser_component_drag_targets_only_its_owned_solid(self):
        body = self.graph.body_names[self.graph.latest_solid_id][1]
        root = Feature.create('Copper fixture','component_create',new_component_parameters('Copper fixture'))
        assign = Feature.create('Assign fixture handle','component_assign',{'body_ids':[body],'destination':root.id},
                                self.graph.latest_solid_id)
        graph = self.graph.inserting(len(self.graph.features),[root,assign])
        records,_,_ = component_occurrence_projection(graph)
        occurrence = records[root.id].occurrence.identity
        self.manager.install_parametric_graph(graph,reset_history=True)
        def target():
            item = self.browser.object_rows[('component',occurrence)]
            self.browser.scrollToItem(item)
            self.app.processEvents()
            rect = self.browser.visualItemRect(item)
            self.assertTrue(rect.isValid())
            return self.browser.viewport().mapToGlobal(QtCore.QPoint(rect.left()+55,rect.center().y()))

        labels = self._exercise(target,accept=True)
        self.assertIn('Target component: Copper fixture',labels)
        self.assertIsNone(self.manager.parametric_graph.body_material(0))
        self.assertEqual(self.manager.parametric_graph.body_material(1)['density_kg_m3'],8960.)

    def material_component(self):
        outside = Feature.create('Unrelated center piece', 'primitive', {
            'type': 'box', 'dimensions': [2., 2., 3.], 'position': [4., 5., 0.],
        }, self.graph.latest_solid_id)
        graph = self.graph.inserting(len(self.graph.features), [outside])
        names = graph.body_names[graph.latest_solid_id]
        initial = Feature.create('Paired fixture', 'component_create', new_component_parameters('Paired fixture'))
        assign = Feature.create('Assign two independent handles', 'component_assign', {
            'body_ids': list(names[:2]), 'destination': initial.id,
        }, graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [initial, assign])
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.graph, self.part = graph, graph.latest_solid
        self.plotter.render()
        occurrence = component_occurrence_projection(graph)[0][initial.id].occurrence.identity
        return occurrence

    def test_native_component_scope_highlights_and_assigns_exact_owned_group(self):
        occurrence = self.material_component()
        target = self.top_faces()[0]
        expected = {face for index in (0, 1) for face in self.manager.solid_body_face_ids(index)}
        self.assertIsNone(visible_component_at_body(self.graph, 2))
        self.assertEqual(visible_component_at_body(self.graph, 1)[0], occurrence)
        labels = self._exercise(lambda:self.screen_face(target), accept=True, canvas=True, component=True,
                                expected_hover_faces=expected)
        self.assertIn('Target component: Paired fixture', labels)
        result = self.manager.parametric_graph
        self.assertEqual([result.body_material(i)['density_kg_m3'] for i in (0, 1)], [8960., 8960.])
        self.assertIsNone(result.body_material(2))
        self.assertEqual(result.body_names, self.graph.body_names)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_component_mode_does_not_fall_back_to_a_root_body_or_hidden_group(self):
        self.material_component()
        self._exercise(lambda:self.screen_face(self.top_faces()[2]), accept=False, expects_review=False,
                       canvas=True, component=True)
        self.browser.set_object_visibility({('body',1):False})
        self.assertIn(1, self.browser.hidden_bodies)
        self.assertIsNone(visible_component_at_body(self.graph, 0, self.browser.hidden_bodies))
        self._exercise(lambda:self.screen_face(self.top_faces()[0]), accept=False, expects_review=False,
                       canvas=True, component=True)
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertFalse(self.manager.graph_undo)

    def test_component_visibility_changed_during_review_prevents_assignment(self):
        self.material_component()
        self._exercise(lambda:self.screen_face(self.top_faces()[0]), accept=True, canvas=True,
                       component=True, before_confirm=lambda:self.browser.set_object_visibility({('body',1):False}))
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertFalse(self.manager.graph_undo)

    def test_unnamed_boolean_body_is_explicitly_reviewed_once_and_undo_removes_its_new_id(self):
        graph, cut, selected, other, named = identity_fixture.split_stock()
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.part = graph.latest_solid
        body = self.part.solids()[selected]
        x = body.center().X
        self.plotter.camera_position = [(x,0.,40.),(x,0.,0.),(0.,1.,0.)]
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 9.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        face = self.top_faces()[selected]
        self.assertIsNone(graph.body_names[cut.id][selected])
        labels = self._exercise(lambda:self.screen_face(face),accept=False,canvas=True)
        self.assertTrue(any('Selected bodies without IDs: 1.' in note for note in labels))
        self.assertIs(self.manager.parametric_graph,graph)
        labels = self._exercise(lambda:self.screen_face(face),accept=True,canvas=True)
        self.assertTrue(any('Applying assigns IDs and material together.' in note for note in labels))
        revised = self.manager.parametric_graph
        self.assertTrue(revised.body_names[revised.latest_solid_id][selected])
        self.assertIsNone(revised.body_names[revised.latest_solid_id][other])
        self.assertEqual(revised.body_material(named),identity_fixture.BRASS)
        self.assertEqual(revised.body_material(selected)['density_kg_m3'],8960.)
        self.assertIs(revised.latest_solid,graph.latest_solid)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertIsNone(self.manager.parametric_graph.body_names[cut.id][selected])
