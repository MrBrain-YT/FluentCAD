"""Native multi-repair review. The original graph stays intact until Apply All."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_face_relink import make_reviewed_face_replacement
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot

import test_group_lost_projections as group_fixture
import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture


def lines(plane, name, ordinates):
    return Feature.create(name, 'planar_sketch', {
        'points': {f'{letter}{i}': [x, y] for i, y in enumerate(ordinates)
                   for letter, x in (('a', -3.), ('b', 3.))},
        'entities': [{'type': 'line', 'points': [f'a{i}', f'b{i}']} for i in range(len(ordinates))],
    }, plane.id)


def design():
    plane = Feature.create('Plane', 'datum_plane', {})
    previous = lines(plane, 'Former source', (-4., -2.))
    available = lines(plane, 'Replacement sketch', (-3., 1., 4.))
    retained = lines(plane, 'Still connected', (6.,))
    target = Feature.create('Target', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([plane, previous, available, retained, target])
    installed = [pick(graph, previous, i, name)[1] for i, name in enumerate(('lower', 'upper'))]
    installed.append(pick(graph, retained, 0, 'retained')[1])
    graph.edit(target.id, parameters={'entities': [], 'links': installed})
    return graph.without_features([previous]), target, available, retained


def pick(graph, source, index, key):
    link, geometry = make_sketch_link('project', 'sketch_curve', source.id, graph.results[source.id],
                                      index, None, cad.Plane.XY, link_id=key)
    return key, link, geometry


def references(graph, target):
    return {item['id']: item for item in graph.feature_step(target.id).parameters['links']}


def y_at_midpoint(graph, target, key):
    return dict(graph.results[target.id].linked_edges)[key + ':link'].position_at(.5).Y


class GroupRelinkModelTest(unittest.TestCase):
    def test_batch_keeps_order_and_identity_and_restores_all_records_through_archive(self):
        base, target, source, retained = design()
        before = base.to_data()
        replacement = relink_lost_projections(base, target.id, (
            pick(base, source, 1, 'upper'), pick(base, source, 0, 'lower'),
        ))
        self.assertEqual(list(references(replacement, target)), ['lower', 'upper', 'retained'])
        self.assertEqual(references(replacement, target)['retained'], references(base, target)['retained'])
        self.assertEqual(references(replacement, target)['lower']['source_id'], source.id)
        self.assertEqual(references(replacement, target)['upper']['source_id'], source.id)
        self.assertAlmostEqual(y_at_midpoint(replacement, target, 'lower'), -3.)
        self.assertAlmostEqual(y_at_midpoint(replacement, target, 'upper'), 1.)
        self.assertEqual(base.to_data(), before)
        self.assertEqual(len(lost_projections(base, target.id)), 2)
        self.assertFalse(lost_projections(replacement, target.id))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'linked-after-review.fcad'
            save_snapshot(filename, None, [], [], feature_graph=replacement)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), replacement.to_data())
        changed = next(step.parameters for step in reopened.features if step.id == source.id)
        changed['points']['b1'][1] = 4.5
        reopened.edit(source.id, parameters=changed)
        self.assertAlmostEqual(y_at_midpoint(reopened, target, 'upper'), 2.75)
        self.assertAlmostEqual(y_at_midpoint(reopened, target, 'lower'), -3.)
        self.assertAlmostEqual(y_at_midpoint(reopened, target, 'retained'), 6.)

    def test_face_and_ellipse_recover_together_without_retargeting_dependent_body(self):
        graph, target = group_fixture.design(consumer=True)
        origin = graph.feature_step(target.id).input_id
        plate = Feature.create('Replacement plate', 'primitive', {
            'type': 'box', 'dimensions': [5., 6., 4.],
        })
        oval = Feature.create('Replacement oval', 'planar_sketch', {
            'points': {'o': [9., 1.]},
            'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': 1.4, 'radius_y': .8}],
        }, origin)
        index = next(i for i, item in enumerate(graph.features) if item.id == target.id)
        graph = graph.inserting(index, [plate, oval])
        old = graph.results[target.id]
        model = graph.results[plate.id]
        top = max(range(len(model.faces())), key=lambda i: model.faces()[i].center().Z)
        face = references(graph, target)['face']
        proposed, outline = make_reviewed_face_replacement(face, plate.id, model, top,
                                                            graph.body_names[plate.id], old.plane)
        fixed = relink_lost_projections(graph, target.id, (
            ('face', proposed, outline), pick(graph, oval, 0, 'oval'),
        ))
        self.assertEqual(fixed.results[target.id].profile_keys, old.profile_keys)
        self.assertAlmostEqual(fixed.latest_solid.volume, 60.)
        closed = dict(fixed.results[target.id].linked_edges)['oval:link']
        self.assertEqual(closed.geom_type, cad.GeomType.ELLIPSE)
        self.assertAlmostEqual(closed.bounding_box().center().X, 9., places=6)
        self.assertEqual([row.identifier for row in lost_projections(fixed, target.id)], ['spline'])
        self.assertEqual(set(fixed.link_issues[target.id]), {'spline'})
        self.assertEqual(references(fixed, target)['spline'], references(graph, target)['spline'])
        self.assertEqual(fixed.results[target.id].linked_edges[0][1].geom_type, cad.GeomType.LINE)

    def test_same_geometry_cannot_satisfy_two_replacements_or_steal_a_live_link(self):
        graph, target, source, retained = design()
        before = graph.to_data()
        first = pick(graph, source, 0, 'lower')
        with self.assertRaisesRegex(ValueError, 'already projected'):
            relink_lost_projections(graph, target.id, (first, pick(graph, source, 0, 'upper')))
        with self.assertRaisesRegex(ValueError, 'already projected'):
            relink_lost_projections(graph, target.id, (first, pick(graph, retained, 0, 'upper')))
        self.assertEqual(graph.to_data(), before)
        self.assertIn('lower', graph.link_issues[target.id])
        self.assertIn('upper', graph.link_issues[target.id])

    def test_invalid_replacement_and_stale_rows_do_not_install_valid_picks(self):
        graph, target, source, _ = design()
        before = graph.to_data()
        lower, upper = [pick(graph, source, i, key) for i, key in enumerate(('lower', 'upper'))]
        wrong_identity = 'upper', {**upper[1], 'id': 'other'}, upper[2]
        with self.assertRaisesRegex(ValueError, 'identity'):
            relink_lost_projections(graph, target.id, (lower, wrong_identity))
        with self.assertRaisesRegex(ValueError, 'only once'):
            relink_lost_projections(graph, target.id, (lower, lower))
        with self.assertRaisesRegex(ValueError, 'no longer'):
            relink_lost_projections(graph, target.id, (lower, ('retained', upper[1], upper[2])))
        with self.assertRaisesRegex(ValueError, 'at most'):
            relink_lost_projections(graph, target.id, (lower,) * 13)
        self.assertEqual(graph.to_data(), before)

    def test_missing_new_source_discards_the_entire_candidate(self):
        graph, target, source, _ = design()
        before = graph.to_data()
        lower, upper = [pick(graph, source, i, key) for i, key in enumerate(('lower', 'upper'))]
        corrupt = deepcopy(upper[1])
        corrupt['source_id'] = 'missing-after-review'
        with self.assertRaises(ValueError):
            relink_lost_projections(graph, target.id, (lower, ('upper', corrupt, upper[2])))
        self.assertEqual(graph.to_data(), before)


class GroupRelinkViewportTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.base, self.target, self.source, self.retained = design()
        self.manager, self.hover = native_fixture.SketchSceneConstraintsTest.viewport(self, self.target, self.base)
        self.owner = projection_fixture.IndependentSketchProjectionTest.owner(self, self.manager)
        self.owner.plotter = self.owner.window
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.status = []
        self.owner.report_status = self.manager.status_callback = self.status.append
        self.addCleanup(self.manager.stop_sketch_modifier)

    def open_group(self):
        def run(dialog):
            def choose():
                try:
                    dialog.table.selectAll()
                    QtTest.QTest.mouseClick(dialog.relink_group, QtCore.Qt.LeftButton)
                finally:
                    # Selection can enter the event loop while redrawing. Do not
                    # let a separate timeout reject a review during that redraw.
                    if dialog.result() != QtWidgets.QDialog.Accepted:
                        dialog.reject()
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        self.owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertTrue(self.owner.manage_lost_projections())
        panel = self.owner.sketch_modifier_panel
        self.assertEqual(panel.windowTitle(), 'Перепривязка группы')
        self.assertEqual(panel.records.topLevelItemCount(), 2)
        return panel

    def begin_pick(self, panel, index, source=None):
        panel.records.setCurrentItem(panel.records.topLevelItem(index))
        panel.source.setCurrentIndex(panel.source.findData((source or self.source).id))
        self.assertTrue(panel.choose.isEnabled())
        QtTest.QTest.mouseClick(panel.choose, QtCore.Qt.LeftButton)
        self.assertTrue(panel.cancel_pick.isEnabled())

    def choose_line(self, panel, index, y, source=None):
        self.begin_pick(panel, index, source)
        self.hover(0., y)
        self.manager._on_click()

    def test_two_real_viewport_picks_then_one_explicit_group_undo_and_redo(self):
        before = self.base.to_data()
        panel = self.open_group()
        self.assertFalse(panel.apply_button.isEnabled())
        self.choose_line(panel, 0, -3.)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(panel.records.topLevelItem(0).text(1), 'Подготовлено: Replacement sketch')
        self.assertIs(self.manager.history_edit_graph, self.base)
        self.choose_line(panel, 1, 1.)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertIsNone(self.manager.sketch_modifier)
        after = self.manager.history_edit_graph.to_data()
        self.assertNotEqual(before, after)
        self.assertFalse(lost_projections(self.manager.history_edit_graph, self.target.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), after)

    def test_invalid_duplicate_review_can_be_corrected_then_cancelled_with_no_history(self):
        before = self.base.to_data()
        panel = self.open_group()
        self.choose_line(panel, 0, -3.)
        self.choose_line(panel, 1, -3.)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertIn('уже спроецирована', panel.message.text())
        self.assertEqual(len(panel.session.pending), 2)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.clear, QtCore.Qt.LeftButton)
        self.assertFalse(panel.apply_button.isEnabled())
        self.begin_pick(panel, 1)
        QtTest.QTest.mouseClick(panel.cancel_pick, QtCore.Qt.LeftButton)
        self.assertEqual(set(panel.session.pending), {'lower'})
        self.choose_line(panel, 1, 4.)
        self.assertEqual(len(panel.session.actor_groups), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(panel.session.actor_groups, {})
        self.assertEqual(panel.session.pending, {})
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def test_selected_row_compares_old_and_new_without_affecting_exact_links(self):
        before = self.base.to_data()
        panel = self.open_group()
        self.assertFalse(panel.compare.isEnabled())
        self.choose_line(panel, 0, -3.)
        self.choose_line(panel, 1, 1.)
        session = panel.session
        self.assertTrue(panel.compare.isEnabled())
        self.assertAlmostEqual(session.actor_groups['lower'][0].GetProperty().GetOpacity(), .28)
        self.assertAlmostEqual(session.actor_groups['upper'][0].GetProperty().GetOpacity(), 1.)
        panel.compare.setChecked(True)
        self.assertEqual(len(session.review_actors), 1)
        self.assertAlmostEqual(session.review_actors[0].GetProperty().GetOpacity(), .66)
        self.assertFalse(session.review_actors[0].GetPickable())
        self.assertAlmostEqual(session.review_actors[0].GetCenter()[1], -2.)
        panel.records.setCurrentItem(panel.records.topLevelItem(0))
        self.assertAlmostEqual(session.review_actors[0].GetCenter()[1], -4.)
        self.assertAlmostEqual(session.actor_groups['lower'][0].GetProperty().GetOpacity(), 1.)
        self.assertAlmostEqual(session.actor_groups['upper'][0].GetProperty().GetOpacity(), .28)
        self.begin_pick(panel, 0)
        self.assertFalse(session.review_actors)
        self.assertFalse(panel.compare.isEnabled())
        QtTest.QTest.mouseClick(panel.cancel_pick, QtCore.Qt.LeftButton)
        self.assertEqual(len(session.review_actors), 1)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        panel.compare.setChecked(False)
        self.assertFalse(session.review_actors)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(session.actor_groups, {})
        self.assertFalse(session.review_actors)
        self.assertAlmostEqual(y_at_midpoint(self.manager.history_edit_graph, self.target, 'lower'), -3.)

    def test_editing_another_graph_invalidates_the_review_before_commit(self):
        panel = self.open_group()
        self.choose_line(panel, 0, -3.)
        self.choose_line(panel, 1, 1.)
        newer = FeatureGraph.from_data(self.base.to_data(), previous=self.base)
        self.manager.history_edit_graph = newer
        self.assertFalse(panel.session.confirm())
        self.assertIn('Эскиз изменился', panel.message.text())
        self.assertEqual(len(lost_projections(newer, self.target.id)), 2)
        self.assertFalse(self.manager.undo_solid())
