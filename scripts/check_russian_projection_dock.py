"""The narrow Russian Sketch dock reports pick, apply, loss and repair coherently."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tests')]

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.main.sketch_projection_targets import SketchProjectionTargets
from UI.main.sketch_projection_pair_review import SketchProjectionPairReview
from UI.main.sketch_projection_vector_source import SketchProjectionVectorSource
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_eccentric_planar_region import disk_model
from test_group_relink_projections import design as review_design
from test_projection_target_features import target_features
from test_associative_projection_direction import with_guide
from test_projection_direction_repair import lost_guides
from test_model_projection_direction import with_direction_body


def demo():
    graph, _, surface, upper, source = disk_model('line')
    args = {'points': {'a': [-11., 1.], 'b': [11., 1.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}]}
    graph.edit(source.id, parameters=args)
    replacement = Feature.create('Новая опорная кривая', 'planar_sketch', args, upper.id)
    sketch = Feature.create('Диск с двумя отверстиями', 'planar_sketch', {'entities': []}, upper.id)
    return graph.inserting(len(graph.features), (replacement, sketch)), surface, source, replacement, sketch


class RussianProjectionWorkflowTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() == 'offscreen':
            self.skipTest('Requires a native Qt display for the embedded renderer and dock.')
        folder = self.enterContext(TemporaryDirectory())
        self.folder = Path(folder)
        original_settings = QtCore.QSettings
        case_settings = original_settings(str(self.folder / 'preferences.ini'), original_settings.IniFormat)
        # Configure the actual window without touching the user's Qt settings.
        with patch('PySide6.QtCore.QSettings', return_value=case_settings):
            self.window = QtWidgets.QMainWindow()
            self.central = QtWidgets.QWidget()
            self.view = LayoutManager(self.window, self.central)
        self.window.setCentralWidget(self.central)
        self.window.setLocale(QtCore.QLocale('ru_RU'))
        self.view.set_theme('dark')
        self.view.shell_language.configure('Russian', True)
        self.window.resize(1000, 740)
        self.window.show()
        self.app.processEvents()
        self.manager = self.view.action_manager
        self.view.operation_panel.preferred_width = 300
        self.addCleanup(self.view.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.close_editor)

    def close_editor(self):
        if self.manager.sketch_editing and self.manager.history_edit_id:
            self.view.stop_sketch_modifier()
            self.manager.cancel_history_sketch()

    def edit(self, graph, sketch):
        self.close_editor()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.view.edit_project_sketch(sketch)
        self.app.processEvents()

    def start(self, source, target, repair=None):
        def select(kind, title, *, allowed):
            selected = {'sketch_curve': source.id, 'projection_face': target.id}[kind]
            self.assertIn(selected, allowed)
            return selected

        with patch.object(self.view, 'choose_sketch_link_source', side_effect=select):
            self.assertTrue(self.view.start_sketch_surface_projection(repair_id=repair))
        panel = self.view.sketch_modifier_panel
        self.assertEqual(panel.message.text(),
                         'Выберите прямой отрезок исходного эскиза.' if repair
                         else 'Выберите именованную кривую исходного эскиза.')
        self.assertEqual(panel.done_button.text(), 'Готово')
        self.app.processEvents()
        self.assertEqual(self.view.operation_panel.width(), 300)
        self.assertGreater(self.view.operation_panel.y(), self.view.navigation_cube.geometry().bottom())
        return panel, self.manager.sketch_modifier

    def pick_line_and_face(self, session):
        source_id, = session.lines
        # The viewport pickers yield the offered stable keys; exercise the
        # real two-stage interpreter and native projection after selection.
        with patch.object(session, '_picked_source', return_value=source_id):
            session.apply()
        self.assertEqual(self.window.statusBar().currentMessage(), 'Теперь выберите грань целевого тела.')
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        self.assertIn('7 рёбер', self.window.statusBar().currentMessage())

    def test_russian_cursor_guides_apply_and_repair_keep_role_and_geometry(self):
        graph, surface, source, replacement, sketch = demo()
        self.edit(graph, sketch)
        before = self.manager.history_edit_graph.to_data()
        panel, session = self.start(source, surface)
        direction = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        direction.setCurrentIndex(direction.findData('closest'))
        self.pick_line_and_face(session)
        review = panel.findChild(SketchIntersectionReview)
        tree = review.rows
        row = tree.topLevelItem(0)
        self.assertTrue(row.isExpanded())
        self.assertEqual(row.childCount(), 7)
        self.assertNotEqual(row.child(2).text(0), row.child(4).text(0))
        self.app.processEvents()
        if self.app.platformName() == 'xcb' and os.getenv('QT_SCALE_FACTOR') == '1.5':
            self.assertAlmostEqual(self.window.devicePixelRatio(), 1.5)
        for i, n in ((2, 1), (4, 2)):
            child = row.child(i)
            role = f'Отверстие №{n}'
            self.assertTrue(child.text(0).startswith(role))
            self.assertIn('Дуга окружности', child.toolTip(0))
            self.assertIn(f'Круглое отверстие {n}', child.data(0, QtCore.Qt.AccessibleTextRole))
            self.assertIn(' мм', child.toolTip(1))
            # A narrow dock may elide the trailing step number, not the
            # boundary identifier needed to distinguish the two holes.
            rect = tree.visualRect(tree.indexFromItem(child))
            self.assertGreaterEqual(rect.width(), tree.fontMetrics().horizontalAdvance(role) + 6)
        tree.setCurrentItem(row.child(3))
        tree.setFocus()
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Down)
        selected = row.child(4).data(0, QtCore.Qt.UserRole)
        self.assertEqual(tree.currentItem(), row.child(4))
        self.assertEqual(session.highlighted_section, selected)
        guides = panel.findChild(QtWidgets.QCheckBox, 'sketchClosestEndpointGuides')
        guides.click()
        self.assertTrue(guides.isChecked())
        self.assertEqual(session.highlighted_section, selected)
        self.assertEqual(tree.currentItem().data(0, QtCore.Qt.UserRole), selected)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(panel.message.text(), 'Проекция добавлена. Продолжите выбор или нажмите «Готово».')
        applied = self.manager.history_edit_graph
        link, = applied.feature_step(sketch.id).parameters['links']
        self.assertEqual(len(link['section_topology'][0]['types']), 7)
        self.assertEqual(sum(role.startswith('opening:') for role in link['section_roles']), 2)
        if self.manager.sketch_editing:
            self.close_editor()

        # Change the original curve so it no longer crosses either rim.
        broken = FeatureGraph.from_data(applied.to_data(), previous=applied)
        broken.edit(source.id, parameters={'points': {'a': [-2., 4.], 'b': [2., 4.]},
                                          'entities': [{'type': 'line', 'points': ['a', 'b']}]})
        lost, = lost_projections(broken, sketch.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertTrue(lost.can_relink)
        self.edit(broken, sketch)
        panel, session = self.start(replacement, surface, repair=lost.identifier)
        self.pick_line_and_face(session)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(panel.message.text(), 'Связь проекции восстановлена.')
        repaired = self.manager.history_edit_graph
        self.assertFalse(lost_projections(repaired, sketch.id))
        saved = self.folder / 'Проекция.fcad'
        save_snapshot(saved, repaired.latest_solid, [], [], feature_graph=repaired)
        loaded = load_snapshot(saved, include_feature_graph=True)[-1]
        reopened, = loaded.feature_step(sketch.id).parameters['links']
        self.assertEqual(reopened['id'], link['id'])
        self.assertEqual(reopened['source_id'], replacement.id)
        for key in ('direction_mode', 'section_topology', 'section_roles'):
            self.assertEqual(reopened[key], link[key])
        self.assertFalse(lost_projections(loaded, sketch.id))

    def test_group_relink_fits_dock_and_keeps_live_sketch_until_apply(self):
        graph, sketch, replacement, _ = review_design()
        self.edit(graph, sketch)
        plotter = self.view.plotter
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 9.
        plotter.render()
        initial = self.manager.history_edit_graph.to_data()
        run = self.view.panel_inputs.exec_dialog

        def review_group(dialog):
            def click_group():
                dialog.table.selectAll()
                self.assertTrue(dialog.relink_group.isEnabled())
                QtTest.QTest.mouseClick(dialog.relink_group, QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, click_group)
            return run(dialog)

        with patch.object(self.view.panel_inputs, 'exec_dialog', side_effect=review_group):
            self.assertTrue(self.view.manage_lost_projections())
        panel = self.view.sketch_modifier_panel
        self.app.processEvents()
        self.assertEqual(panel.windowTitle(), 'Перепривязка группы')
        self.assertGreater(self.view.operation_panel.y(), self.view.navigation_cube.geometry().bottom())
        self.assertFalse(panel.apply_button.isEnabled())

        for row, y in enumerate((-3., 1.)):
            panel.records.setCurrentItem(panel.records.topLevelItem(row))
            panel.source.setCurrentIndex(panel.source.findData(replacement.id))
            QtTest.QTest.mouseClick(panel.choose, QtCore.Qt.LeftButton)
            plotter.renderer.SetWorldPoint(0., y, 0., 1.)
            plotter.renderer.WorldToDisplay()
            x, py, _ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(py))
            self.manager._on_hover()
            self.manager._on_click()
            self.assertEqual(panel.records.topLevelItem(row).text(1), 'Подготовлено: Replacement sketch')
            self.assertEqual(self.manager.history_edit_graph.to_data(), initial)
        self.assertTrue(panel.compare.isEnabled())
        panel.compare.setChecked(True)
        self.app.processEvents()
        self.assertEqual(panel.compare.text(), 'Сравнить с последней сохранённой геометрией')
        self.assertEqual(len(panel.session.review_actors), 1)
        self.assertFalse(panel.session.review_actors[0].GetPickable())
        self.assertEqual(self.manager.history_edit_graph.to_data(), initial)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(lost_projections(self.manager.history_edit_graph, sketch.id))
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), initial)

    def test_projection_target_picker_tracks_overlapping_faces_in_the_russian_dock(self):
        graph, source, receiver, first, second = target_features()
        self.edit(graph, receiver)
        panel, session = self.start_cross_target_projection(source, first)
        choice = panel.findChild(SketchProjectionTargets)
        self.assertIsNotNone(choice)
        multiple = panel.findChild(QtWidgets.QCheckBox, 'sketchProjectionMultipleFaces')
        self.assertFalse(panel.form.isRowVisible(choice))
        multiple.setChecked(True)
        self.assertTrue(panel.form.isRowVisible(choice))
        self.assertEqual(choice.active.accessibleName(), 'Объект для выбора граней')
        name, = [key for key, edge in session.lines.items() if edge.center().Y > 0]
        with patch.object(session, '_picked_source', return_value=name):
            session.apply()
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        choice.active.setCurrentIndex(choice.active.findData(second.id))
        self.assertEqual(session.target_id, second.id)
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        self.app.processEvents()
        self.assertGreater(self.view.operation_panel.y(), self.view.navigation_cube.geometry().bottom())
        self.assertEqual(choice.faces.topLevelItemCount(), 2)
        self.assertEqual(len(session.target_outline.outlines), 2)
        self.assertEqual(choice.outlines.text(), 'Показывать контуры целевых граней')
        self.assertTrue(all(not actor.GetPickable() for actors in session.target_outline.outlines.values()
                            for actor in actors))
        row = panel.findChild(SketchIntersectionReview).rows.topLevelItem(1)
        self.assertIn('Lower support · Грань 1', row.text(0))
        choice.faces.setCurrentItem(choice.faces.topLevelItem(0))
        choice.remove.click()
        self.assertEqual(session.faces, [(second.id, 0)])
        self.assertTrue(session.confirm())
        created, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(created['target_face']['feature_id'], second.id)
        self.assertEqual(choice.faces.topLevelItemCount(), 0)

    def test_projection_link_switch_keeps_a_checked_independent_copy(self):
        graph, source, receiver, first, _ = target_features()
        self.edit(graph, receiver)
        panel, session = self.start_cross_target_projection(source, first)
        original = self.manager.history_edit_graph.to_data()
        link_option = panel.findChild(QtWidgets.QCheckBox, 'sketchSurfaceProjectionLink')
        self.assertTrue(link_option.isChecked())
        link_option.setChecked(False)
        source_name = next(iter(session.lines))
        with patch.object(session, '_picked_source', return_value=source_name):
            session.apply()
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        self.assertEqual(panel.apply_button.text(), 'Сохранить независимые кривые')
        self.assertIn('Независимый предпросмотр', panel.message.text())
        self.assertEqual(self.manager.history_edit_graph.to_data(), original)
        panel.apply_button.click()
        applied = self.manager.history_edit_graph.feature_step(receiver.id)
        self.assertFalse(applied.parameters['links'])
        independent, = applied.parameters['detached_links']
        self.assertEqual(independent['geometry']['space'], 'model')
        self.view.stop_sketch_modifier()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), original)

    def test_vector_source_in_the_russian_dock_exposes_local_axes_and_preserves_live_reference(self):
        graph, source, receiver, first, _ = with_guide()
        guide = next(step for step in graph.features if step.name == 'Direction guide')
        self.edit(graph, receiver)
        panel, session = self.start_cross_target_projection(source, first)
        direction = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        source_ui = panel.findChild(SketchProjectionVectorSource)
        self.assertFalse(panel.form.isRowVisible(source_ui))
        direction.setCurrentIndex(direction.findData('vector'))
        self.assertTrue(panel.form.isRowVisible(source_ui))
        self.assertTrue(all(field.isEnabled() for field in panel.numbers))
        source_ui.feature.setCurrentIndex(source_ui.feature.findData(guide.id))
        self.assertTrue(all(not field.isEnabled() for field in panel.numbers))
        self.assertEqual(source_ui.axis.currentData(), 'z')
        self.assertIn('Направление в координатах модели', source_ui.vector.text())
        source_ui.reverse.setChecked(True)
        self.assertEqual(source_ui.reference()['sense'], -1)
        source_ui.reverse.setChecked(False)
        source_name = next(iter(session.lines))
        direction_arrow = panel.findChild(QtWidgets.QCheckBox, 'sketchProjectionShowVectorArrow')
        self.assertEqual(direction_arrow.text(), 'Показывать стрелку направления')
        direction_arrow.setChecked(True)
        with patch.object(session, '_picked_source', return_value=source_name):
            session.apply()
        self.assertEqual(len(session.vector_arrow.actors), 5)
        self.assertTrue(all(not actor.GetPickable() for actor in session.vector_arrow.actors))
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        panel.apply_button.click()
        linked, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(linked['direction_reference'], {'feature_id': guide.id, 'axis': 'z', 'sense': 1})
        self.assertAlmostEqual(self.manager.history_edit_graph.results[receiver.id].linked_edges[0][1].center().X, 1.25)

    def test_direction_repair_uses_fixed_vector_only_after_explicit_confirmation(self):
        graph, sketch, _, _, _, _ = lost_guides()
        self.edit(graph, sketch)
        snapshots = []
        run = self.view.panel_inputs.exec_dialog

        def handle(dialog):
            def click():
                if hasattr(dialog, 'repair_direction'):
                    dialog.table.selectAll()
                    dialog.repair_direction.click()
                else:
                    dialog.fixed_vector.setChecked(True)
                    snapshots.append((dialog.apply_button.isEnabled(), dialog.note.text(),
                                      all(not actor.GetPickable() for actor in dialog.actors),
                                      self.manager.history_edit_graph.to_data()))
                    dialog.apply_button.click()
            QtCore.QTimer.singleShot(0, click)
            QtCore.QTimer.singleShot(2500, dialog.reject)
            return run(dialog)

        before = self.manager.history_edit_graph.to_data()
        with patch.object(self.view.panel_inputs, 'exec_dialog', side_effect=handle):
            self.assertTrue(self.view.manage_lost_projections())
        self.assertEqual(len(snapshots), 1)
        ready, text, unpickable, observed = snapshots[0]
        self.assertTrue(ready and unpickable)
        self.assertIn('Направление не будет меняться', text)
        self.assertEqual(observed, before)
        links = self.manager.history_edit_graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(len(links), 2)
        self.assertTrue(all('direction_reference' not in link for link in links))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
    def test_world_xyz_copy_in_the_russian_panel_keeps_curve_and_face_but_not_direction_link(self):
        graph, source, receiver, first, _ = with_direction_body()
        guide = next(step for step in graph.features if step.name == 'Direction model')
        graph.set_parameters({'guide_angle': 13.})
        self.edit(graph, receiver)
        panel, session = self.start_cross_target_projection(source, first)
        combo = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        combo.setCurrentIndex(combo.findData('vector'))
        direction = panel.findChild(SketchProjectionVectorSource)
        direction.feature.setCurrentIndex(direction.feature.findData(guide.id))
        guide_shape = self.manager.history_edit_graph.results[guide.id]
        local_low = min(range(len(guide_shape.faces())), key=lambda i: guide_shape.faces()[i].center().Z)
        axis_row = next(i for i in range(direction.axis.count()) if tuple(direction.axis.itemData(i)) == ('model_face', local_low))
        direction.axis.setCurrentIndex(axis_row)
        self.assertTrue(direction.copy_xyz.isEnabled())
        self.assertEqual(direction.copy_xyz.text(), 'Скопировать направление в XYZ модели')
        self.assertTrue(direction.pick.isEnabled())
        direction.pick.click()
        self.assertTrue(direction.pick_active)
        self.assertFalse(session.confirm())
        direction.pick_cancel.click()
        self.assertFalse(direction.pick_active)
        vector = direction.resolved
        direction.copy_xyz.click()
        self.assertIsNone(direction.reference())
        self.assertTrue(all(field.isEnabled() for field in panel.numbers))
        for field, value in zip(panel.numbers, vector, strict=True):
            self.assertAlmostEqual(field.value(), value, places=10)
        source_key = next(iter(session.lines))
        with patch.object(session, '_picked_source', return_value=source_key):
            session.apply()
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        panel.apply_button.click()
        linked, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertNotIn('direction_reference', linked)
        self.assertEqual(linked['source_id'], source.id)
        self.assertEqual(linked['target_face']['feature_id'], first.id)

    def test_projection_pairs_are_optional_only_when_unchecked_in_the_russian_review(self):
        graph, source, receiver, first, second = target_features()
        self.edit(graph, receiver)
        panel, session = self.start_cross_target_projection(source, first)
        panel.findChild(QtWidgets.QCheckBox, 'sketchProjectionMultipleFaces').setChecked(True)
        panel.findChild(QtWidgets.QCheckBox, 'sketchProjectionReviewPairs').setChecked(True)
        choices = panel.findChild(SketchProjectionTargets)
        review = panel.findChild(SketchProjectionPairReview)
        name = next(iter(session.lines))
        with patch.object(session, '_picked_source', return_value=name):
            session.apply()
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        choices.active.setCurrentIndex(choices.active.findData(second.id))
        with patch.object(session, '_picked_target', return_value=0):
            session.apply()
        self.assertEqual(review.pairs.topLevelItemCount(), 2)
        self.assertIn('Включено пар: 2', review.summary.text())
        review.pairs.topLevelItem(0).setCheckState(2, QtCore.Qt.Unchecked)
        self.app.processEvents()
        self.assertEqual(review.pairs.topLevelItem(0).text(1), 'Исключена')
        self.assertEqual(len(session.preview_links), 1)
        self.assertFalse(self.manager.history_edit_graph.feature_step(receiver.id).parameters.get('links'))
        panel.apply_button.click()
        link, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['target_face']['feature_id'], second.id)

    def start_cross_target_projection(self, source, feature):
        def select(kind, _title, *, allowed):
            selected = {'sketch_curve': source.id, 'projection_face': feature.id}[kind]
            self.assertIn(selected, allowed)
            return selected

        with patch.object(self.view, 'choose_sketch_link_source', side_effect=select):
            self.assertTrue(self.view.start_sketch_surface_projection())
        self.app.processEvents()
        return self.view.sketch_modifier_panel, self.manager.sketch_modifier


if __name__ == '__main__':
    main()
