"""Choose native reversing and weighted splines through the Russian viewport."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_multi_reversing_sketch_section import EXACT_MULTI_PROJECTIVE_SKETCH_SECTION
from UI.model.exact_projective_reversing_sketch_section import EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION
from UI.model.exact_paired_reversing_sketch_section import (
    EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
)
from test_exact_aligned_projective_sketch_section import aligned_weighted_scene
from UI.model.exact_piecewise_projective_sketch_section import GUIDE_STATION_LAWS
from UI.model.project_to_surface import named_surface_projection_curves
from test_exact_piecewise_projective_sketch_links import weighted_piecewise_scene
from test_exact_projective_reversing_sketch_links import projective_scene
from test_exact_multi_projective_sketch_section import linked_design
import test_native_aligned_reversing_sketch_pick as prior


class NativeProjectiveReversingSketchPickTest(TestCase):
    setUp = prior.NativeAlignedReversingSketchPickTest.setUp
    cleanup_sketch = prior.NativeAlignedReversingSketchPickTest.cleanup_sketch
    click_world = prior.NativeAlignedReversingSketchPickTest.click_world
    click_row = prior.NativeAlignedReversingSketchPickTest.click_row
    choose = prior.NativeAlignedReversingSketchPickTest.choose
    capture = prior.NativeAlignedReversingSketchPickTest.capture

    def test_native_mouse_reviews_exact_branches_and_undo(self):
        self.exercise_weighted_selection(projective_scene, EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION,
                                         'со взвешенной направляющей')

    def test_native_mouse_reviews_original_driver_knots_on_one_projective_guide(self):
        self.exercise_weighted_selection(linked_design, EXACT_MULTI_PROJECTIVE_SKETCH_SECTION,
                                         'через узлы первого сплайна с проективной направляющей')

    def test_native_mouse_keeps_weighted_guide_knot_paths(self):
        self.exercise_weighted_selection(weighted_piecewise_scene, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
                                         'через узлы взвешенной направляющей')

    def test_native_mouse_reviews_shared_weighted_knot(self):
        self.exercise_weighted_selection(aligned_weighted_scene, EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION,
                                         'через общий узел взвешенных сплайнов')

    def exercise_weighted_selection(self, fixture, expected_mode, label):
        graph, first, guide, receiver = fixture()
        for feature, name in ((first, 'Сплайн с разворотом'), (guide, 'Взвешенная направляющая'),
                              (receiver, 'Точное пересечение сплайнов')):
            graph.edit(feature.id, name=name)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(8., -16., 21.), (0., 2.5, 2.3), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 6.3
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source = lambda _kind, title, allowed=None: self.choose(
            guide.id if title == self.owner.shell_language.text('Choose the Second Sketch') else first.id, allowed)

        graph = self.manager.history_edit_graph
        base = graph.to_data()
        self.assertTrue(self.owner.start_sketch_surface_projection(sketch_pair=True),
                        self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        panel = self.owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        QtTest.QTest.mouseClick(exact, QtCore.Qt.LeftButton)
        self.assertTrue(exact.isChecked())
        (driver_key, driver), = named_surface_projection_curves(graph.results[first.id])
        (guide_key, weighted_guide), = named_surface_projection_curves(graph.results[guide.id])
        self.click_world(tuple(driver.position_at(.32)))
        self.assertEqual(session.source, driver_key, self.window.statusBar().currentMessage())
        self.click_world((-3.25, 4.15, 1.))
        self.assertIsNone(session.face)
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(tuple(weighted_guide.position_at(.58)))
        self.assertEqual(session.face, guide_key, self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
        self.assertIn(label, self.window.statusBar().currentMessage())
        link = session.preview_link
        self.assertEqual(link['direction_mode'], expected_mode)
        if expected_mode in (EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION, EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION):
            self.assertEqual(link[GUIDE_STATION_LAWS], ['affine', 'projective'])
            path = '1.1,2.2' if expected_mode == EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION else ',2.'
            matches = [index for index, row in enumerate(session.review_rows) if path in row.analytic_role]
            self.assertTrue(matches)
            index = matches[0]
        elif expected_mode == EXACT_MULTI_PROJECTIVE_SKETCH_SECTION:
            self.assertNotIn(GUIDE_STATION_LAWS, link)
            matches = [index for index, row in enumerate(session.review_rows) if '|1,2/2' in row.analytic_role]
            self.assertEqual(len(matches), 1)
            index = matches[0]
            self.assertEqual(len(session.section_actors[session.review_rows[index].key]), 2)
        else:
            self.assertEqual(len(link['section_roles']), 3)
            index = 1
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), len(link['section_roles']))
        self.assertIn('Точная ветвь', self.click_row(review, index).text(0))
        self.assertEqual(session.highlighted_section, session.review_rows[index].key)
        if expected_mode == EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION:
            self.assertIn('одновременно после 1 / 1', review.note.text())
        if expected_mode == EXACT_MULTI_PROJECTIVE_SKETCH_SECTION:
            self.assertIn('Участки первого сплайна: 1, 2 из 2', review.note.text())
        self.assertEqual(self.manager.history_edit_graph.to_data(), base)
        self.capture()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        self.assertEqual(len(applied.results[receiver.id].linked_edges),
                         sum(len(branch['types']) for branch in link['section_topology']))
        self.assertEqual(applied.feature_step(receiver.id).parameters['links'][0]['section_roles'], link['section_roles'])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), base)
