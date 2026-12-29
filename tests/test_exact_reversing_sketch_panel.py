"""Russian review and pre-apply relink guard for reversing spline sections."""

from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_reversing_sketch_section import EXACT_REVERSING_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_reversing_sketch_section import linked_spline_curtains
import test_sketch_scene_constraints as viewport
import test_zz_sketch_intersection_groups as controls


class ExactReversingSketchPanelTest(TestCase):
    def shell(self, graph, receiver):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.manager, _ = viewport.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        self.owner, self.errors = controls.SectionReviewControlsTest.owner(self, self.manager)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.status = []
        self.manager.status_callback = self.status.append
        self.addCleanup(self.manager.stop_sketch_modifier)

    def start(self, first, second, *, repair_id=None):
        controls.SectionReviewControlsTest.choose(
            self, self.owner, first, second,
            second_title=self.owner.shell_language.text('Choose the Second Sketch'),
        )
        self.assertTrue(self.owner.start_sketch_surface_projection(sketch_pair=True, repair_id=repair_id),
                        (self.errors, self.status))
        panel = self.owner.sketch_modifier_panel
        session = self.manager.sketch_modifier
        self.assertEqual((session.source_id, session.target_id), (first.id, second.id))
        self.assertFalse(panel.apply_button.isEnabled())
        return panel, session

    def pick(self, session):
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        self.manager._on_click()
        self.manager._on_click()
        self.assertIsNotNone(session.source)
        self.assertIsNotNone(session.face)

    def test_selecting_russian_rows_keeps_the_sketch_unchanged_until_apply(self):
        graph, driver, guide, receiver = linked_spline_curtains()
        self.shell(graph, receiver)
        original = self.manager.history_edit_graph.to_data()
        for apply in (False, True):
            with self.subTest(apply=apply):
                panel, session = self.start(driver, guide)
                exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
                self.assertEqual(exact.text(), 'Точное пересечение эскизов')
                tooltip = exact.toolTip()
                self.assertIn('Сначала выберите сплайн с разворотом', tooltip)
                self.assertIn('конечную направляющую', tooltip)
                self.assertIn('подтверждённой проективной параметризацией', tooltip)
                QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
                self.assertTrue(exact.isChecked())
                self.pick(session)
                self.assertTrue(panel.apply_button.isEnabled(), self.status)
                self.assertEqual(session.preview_link['direction_mode'], EXACT_REVERSING_SKETCH_SECTION)
                self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
                before_camera = self.manager.plotter.camera_position
                review = panel.findChild(SketchIntersectionReview)
                self.assertTrue(review.isVisible())
                self.assertEqual(review.rows.topLevelItemCount(), 3)
                for index in range(3):
                    item = review.rows.topLevelItem(index)
                    self.assertEqual(item.text(0), f'Точная ветвь сплайнов {index + 1}')
                    review.rows.setCurrentItem(item)
                    self.assertEqual(session.highlighted_section, f'1:{index + 1}')
                    self.assertIn(f'пересечение {index + 1}', review.note.text())
                    self.assertIn('Начало второго сплайна', review.note.text())
                    self.assertIn('Конец второго сплайна', review.note.text())
                    self.assertIn('−' if index == 1 else '+', review.note.text())
                    self.assertEqual(self.manager.plotter.camera_position, before_camera)
                self.assertEqual(self.manager.history_edit_graph.to_data(), original)
                if apply:
                    QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
                    saved, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
                    self.assertEqual(saved['direction_mode'], EXACT_REVERSING_SKETCH_SECTION)
                    self.assertEqual(len(self.manager.history_edit_graph.results[receiver.id].linked_edges), 3)
                QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
                self.assertEqual(session.preview, [])
                self.assertFalse(session.section_actors)
                if not apply:
                    self.assertEqual(self.manager.history_edit_graph.to_data(), original)
                    self.assertFalse(self.manager.undo_solid())
        saved_data = self.manager.history_edit_graph.to_data()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), original)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), saved_data)

    def test_joined_knot_branch_is_one_row_with_two_native_pieces_in_russian(self):
        from UI.model.exact_multi_reversing_sketch_section import EXACT_MULTI_REVERSING_SKETCH_SECTION
        from test_exact_multi_reversing_sketch_section import linked_multi_driver

        graph, driver, guide, receiver = linked_multi_driver()
        self.shell(graph, receiver)
        before = self.manager.history_edit_graph.to_data()
        panel, session = self.start(driver, guide)
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
        self.pick(session)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(session.preview_link['direction_mode'], EXACT_MULTI_REVERSING_SKETCH_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        joined, = [row for row in session.review_rows if row.pieces == 2]
        item = review.rows.topLevelItem(joined.branch - 1)
        review.rows.setCurrentItem(item)
        self.assertIn('Участки первого сплайна: 1, 2 из 2', review.note.text())
        self.assertEqual(session.highlighted_section, joined.key)
        self.assertEqual(len(session.section_actors[joined.key]), 2)
        self.assertTrue(all(not actor.GetPickable() for actor in session.section_actors[joined.key]))
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        saved, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['section_topology'][joined.branch - 1]['types'], ['BEZIER', 'BEZIER'])
        names = [name for name, _ in self.manager.history_edit_graph.results[receiver.id].linked_edges]
        self.assertEqual(sum(name.startswith(f"{saved['id']}:section:{joined.branch}:") for name in names), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_russian_review_exposes_the_piece_path_on_both_spline_supports(self):
        from UI.model.exact_paired_reversing_sketch_section import EXACT_PAIRED_REVERSING_SKETCH_SECTION
        from test_exact_paired_reversing_sketch_section import linked_paired_sources

        graph, driver, guide, receiver = linked_paired_sources()
        self.shell(graph, receiver)
        before = self.manager.history_edit_graph.to_data()
        panel, session = self.start(driver, guide)
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
        self.pick(session)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(session.preview_link['direction_mode'], EXACT_PAIRED_REVERSING_SKETCH_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        joined = max(session.review_rows, key=lambda row: row.pieces)
        self.assertGreaterEqual(joined.pieces, 3)
        review.rows.setCurrentItem(review.rows.topLevelItem(joined.branch - 1))
        self.assertIn('Участки первого / второго сплайна', review.note.text())
        raw = joined.analytic_role.split('|', 1)[1].split('/', 1)[0].split(',')
        for pair in raw:
            self.assertIn(pair.replace('.', ' / '), review.note.text())
        self.assertEqual(session.highlighted_section, joined.key)
        self.assertEqual(len(session.section_actors[joined.key]), joined.pieces)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_russian_review_distinguishes_a_verified_common_knot_of_both_splines(self):
        from UI.model.exact_paired_reversing_sketch_section import EXACT_ALIGNED_REVERSING_SKETCH_SECTION
        from test_exact_paired_reversing_sketch_section import linked_aligned_sources

        graph, driver, guide, receiver = linked_aligned_sources()
        self.shell(graph, receiver)
        before = self.manager.history_edit_graph.to_data()
        panel, session = self.start(driver, guide)
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
        self.pick(session)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(session.preview_link['direction_mode'], EXACT_ALIGNED_REVERSING_SKETCH_SECTION)
        joint, = [row for row in session.review_rows if '1.1,2.2' in row.analytic_role]
        review = panel.findChild(SketchIntersectionReview)
        review.rows.setCurrentItem(review.rows.topLevelItem(joint.branch - 1))
        self.assertIn('одновременно после 1 / 1', review.note.text())
        self.assertEqual(session.highlighted_section, joint.key)
        self.assertEqual(len(session.section_actors[joint.key]), joint.pieces)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        saved, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], EXACT_ALIGNED_REVERSING_SKETCH_SECTION)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_repair_rejects_reversed_guide_before_preview_despite_three_equal_edges(self):
        graph, driver, guide, receiver = linked_spline_curtains()
        record, original_geometry = linked_recipe(graph, driver, guide)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [record]})
        nominal = graph.feature_step(guide.id)
        correct = Feature.create('Опора с исходным направлением', 'planar_sketch',
                                 nominal.parameters, nominal.input_id)
        receiver_index = next(i for i, item in enumerate(graph.features) if item.id == receiver.id)
        graph = graph.inserting(receiver_index, [correct])
        parameters = dict(nominal.parameters)
        entity = parameters['entities'][0]
        parameters['entities'] = [{**entity, 'points': entity['points'][::-1]}]
        graph.edit(guide.id, parameters=parameters)
        alternate, reversed_geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(len(original_geometry.edges), 3)
        self.assertEqual(alternate['section_topology'], record['section_topology'])
        self.assertNotEqual(alternate['section_roles'], record['section_roles'])
        self.assertTrue(lost_projections(graph, receiver.id))
        for (_, original), (_, reversed_edge) in zip(original_geometry.edges, reversed_geometry.edges, strict=True):
            self.assertAlmostEqual(original.length, reversed_edge.length, places=7)

        self.shell(graph, receiver)
        before = self.manager.history_edit_graph.to_data()
        panel, session = self.start(driver, guide, repair_id=record['id'])
        self.pick(session)
        self.assertFalse(session.preview_link)
        self.assertFalse(session.review_rows)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertTrue(any('порядок и направление пересечений' in line for line in self.status), self.status)
        self.assertFalse(session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)

        panel, session = self.start(driver, correct, repair_id=record['id'])
        self.pick(session)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(session.preview_link['section_roles'], record['section_roles'])
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        repaired = self.manager.history_edit_graph
        self.assertFalse(lost_projections(repaired, receiver.id))
        link, = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['id'], record['id'])
        self.assertEqual(link['target_sketch']['feature_id'], correct.id)
        self.assertEqual(len(repaired.results[receiver.id].linked_edges), 3)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
