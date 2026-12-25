"""Native Relink respects elliptical sources, trimmed faces and corner markers."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_single_side_corners as corner_fixture
from test_sketch_redefine_tilted_closest_paths import design as extended_receiver
from test_tilted_ellipse_sector_corners import fixture as cylinder_fixture
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import available_projection_curves
from UI.model.sketch_tilted_ellipse_cone import TILTED_ELLIPSE_CONE_MODES
from UI.model.sketch_tilted_ellipse_cylinder import TILTED_ELLIPSE_CYLINDER_MODES


def fixture_for_repair():
    graph, stock, source, receiver, key, index = corner_fixture.design()
    frame = graph.features[1]
    datum = Feature.create('Плоскость другого исходного эскиза', 'datum_plane', {
        **frame.parameters, 'origin': [0., 0., 10.65],
    })
    alternate = Feature.create('Другой наклонный эллипс', 'planar_sketch', source.parameters, datum.id)
    graph = graph.inserting(len(graph.features)-1, [datum, alternate])
    args = source.id, graph.results[source.id], key, stock.id, graph.results[stock.id], index, graph.body_names[stock.id]
    link, _ = make_surface_projection(*args, closest=True)
    graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
    graph.set_parameters({**graph.parameters, 'altitude': 9.5})
    return graph, stock, source, alternate, receiver, index, link


class TiltedProjectionRelinkTest(TestCase):
    def test_source_pickers_only_offer_named_ellipses_for_each_tilted_round_recipe(self):
        graph, _, source, _, _, _ = corner_fixture.design()
        params = dict(source.parameters)
        graph.edit(source.id, parameters={**params, 'points': {**params['points'], 'other': [13., 7.]},
                                          'entities': [*params['entities'],
                                                       {'type': 'circle', 'center': 'other', 'radius': 1.5}]})
        sketch = graph.results[source.id]
        self.assertEqual({edge.geom_type for edge in available_projection_curves(sketch).values()},
                         {cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE})
        for mode in (*TILTED_ELLIPSE_CONE_MODES, *TILTED_ELLIPSE_CYLINDER_MODES):
            with self.subTest(mode=mode):
                curve, = available_projection_curves(sketch, mode).values()
                self.assertEqual(curve.geom_type, cad.GeomType.ELLIPSE)

    def test_native_cone_relink_rejects_changed_plateau_before_apply_and_accepts_matching_new_source(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, alternate, receiver, index, original = fixture_for_repair()
        lost, = lost_projections(graph, receiver.id)
        self.assertTrue(lost.can_relink)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        baseline = manager.history_edit_graph.to_data()
        choices, statuses = [], []
        owner.report_status = statuses.append
        manager.status_callback = statuses.append

        def pick_and_review(selection):
            def choose(kind, title, *, allowed):
                wanted = selection if kind == 'sketch_curve' else stock.id
                choices.append((kind, wanted, set(allowed)))
                self.assertIn(wanted, allowed)
                return wanted

            owner.choose_sketch_link_source = choose
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']), statuses)
            panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
            session._picked_source = lambda: next(iter(session.lines))
            session._picked_target = lambda: index
            manager._on_click()
            manager._on_click()
            return panel, session

        panel, session = pick_and_review(source.id)
        self.assertFalse(session.preview_links)
        self.assertTrue(any('исходные угловые участки проекции' in text for text in statuses), statuses)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertEqual(lost_projections(manager.history_edit_graph, receiver.id)[0].identifier, original['id'])
        owner.stop_sketch_modifier()
        panel, session = pick_and_review(alternate.id)
        pending, = session.preview_links
        self.assertEqual(pending['source_id'], alternate.id)
        self.assertEqual(pending['section_corner_roles'], original['section_corner_roles'])
        self.assertEqual(pending['section_topology'], original['section_topology'])
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        after = manager.history_edit_graph
        self.assertFalse(lost_projections(after, receiver.id))
        saved, = after.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'], original['id'])
        self.assertEqual(saved['source_id'], alternate.id)
        self.assertEqual(saved['target_face'], original['target_face'])
        self.assertEqual([kind for kind, _, _ in choices], ['sketch_curve', 'projection_face']*2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())

    def test_native_cylinder_relink_filters_out_planar_distractor_and_keeps_reviewed_corners(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, receiver, _, _, _, recipe, _ = extended_receiver(cylinder_fixture)
        graph.set_parameters({**graph.parameters, 'start': 38.})
        lost, = lost_projections(graph, receiver.id)
        self.assertTrue(lost.can_relink)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        seen = []

        def choose(kind, title, *, allowed):
            seen.append((kind, set(allowed)))
            return source.id if kind == 'sketch_curve' else stock.id

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=recipe['id']))
        session = manager.sketch_modifier
        self.addCleanup(owner.stop_sketch_modifier)
        self.assertIn(source.id, seen[0][1])
        self.assertIn(stock.id, seen[1][1])
        self.assertTrue(all(edge.geom_type == cad.GeomType.ELLIPSE for edge in session.lines.values()))
        self.assertEqual(session.original_corner_roles, recipe['section_corner_roles'])
