"""Review and select one exact circular inner rim with the native mouse."""
from unittest import TestCase

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_spline_elliptic_circular_rim import PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS
from UI.model.sketch_spline_elliptic_knot_rim import PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_inside_rim import PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
    PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST, PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
)
from test_elliptic_spline_shared_endpoint_rim import shared_rim_scene, single_span_shared_rim_scene
from test_elliptic_spline_two_endpoint_rims_links import two_endpoint_scene
from UI.model.sketch_spline_elliptic_endpoint_rim import PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST
from test_elliptic_spline_endpoint_rim_links import endpoint_rim_scene
from test_elliptic_spline_inside_rim_links import inside_rim_scene
from test_elliptic_spline_circular_rim_links import rim_scene
from test_elliptic_spline_knot_rim_links import knot_rim_scene
from test_elliptic_spline_multi_rim_links import multi_rim_scene
from UI.model.sketch_spline_elliptic_multi_rim import PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST
import test_native_elliptic_spline_projection_pick as prior


class NativeEllipticSplineRimPickTest(TestCase):
    setUp = prior.NativeEllipticSplineProjectionPickTest.setUp
    cleanup_sketch = prior.NativeEllipticSplineProjectionPickTest.cleanup_sketch
    click_world = prior.NativeEllipticSplineProjectionPickTest.click_world
    choose = prior.NativeEllipticSplineProjectionPickTest.choose
    prepare = prior.NativeEllipticSplineProjectionPickTest.prepare
    capture = prior.NativeEllipticSplineProjectionPickTest.capture

    def test_exact_native_circle_arc_is_individually_reviewable_before_apply(self):
        self.exercise_rim(rim_scene, (-4., 0., 0.), PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST,
                          'дугой по кромке отверстия', 4, ((1, 1),))

    def test_exact_native_circle_arc_crosses_the_original_spline_knot(self):
        self.exercise_rim(knot_rim_scene, (0., 0., 0.), PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST,
                          'через узел сплайна', 3, ((1, 1),))

    def test_exact_native_arcs_keep_opening_one_and_three_and_highlight_separately(self):
        self.exercise_rim(multi_rim_scene, (-4., 0., 0.), PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST,
                          'несколько круглых отверстий', 5, ((1, 1), (3, 3)))

    def test_spline_wholly_over_one_opening_keeps_two_independently_reviewable_arcs(self):
        self.exercise_rim(inside_rim_scene,(4.,0.,0.),PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST,
                          'целиком над круглым отверстием',2,((0,3),(1,3)))

    def test_one_terminal_span_keeps_one_exact_rim_and_material_edge(self):
        self.exercise_rim(endpoint_rim_scene,(4.,0.,0.),PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST,
                          'Конец сплайна над круглым отверстием',2,((1,3),))

    def test_two_terminal_owners_highlight_both_exact_arcs_separately(self):
        self.exercise_rim(two_endpoint_scene,(-4.,0.,0.),PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
                          'Концы сплайна над разными круглыми отверстиями',3,((0,1),(2,3)))

    def test_same_opening_terminal_arcs_render_independently_and_leave_gap(self):
        self.exercise_shared_rim(cancel=False)

    def test_single_native_span_has_two_pickable_review_rows_and_one_material_piece(self):
        self.exercise_rim(single_span_shared_rim_scene, (0., 0., 0.),
                          PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,
                          'Оба конца сплайна над одним круглым отверстием', 3, ((0, 1), (2, 1)),
                          unused_rim_point=(0., -1.8, 0.))

    def test_same_opening_cancel_leaves_no_preview_or_saved_reference(self):
        self.exercise_shared_rim(cancel=True)

    def exercise_shared_rim(self, *, cancel):
        self.exercise_rim(shared_rim_scene, (0., 0., 0.), PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,
                          'Оба конца сплайна над одним круглым отверстием', 4, ((0, 1), (3, 1)),
                          unused_rim_point=(0., -1.8, 0.), cancel=cancel)

    @staticmethod
    def rendered_distance(actor, point):
        mapper = actor.GetMapper()
        mapper.Update()
        mesh = pv.wrap(mapper.GetInput())
        _, hit = mesh.find_closest_cell(point, return_closest_point=True)
        return float(np.linalg.norm(hit - np.asarray(point)))

    def exercise_rim(self, fixture, hole_center, expected_mode, caption, count, arc_positions, *,
                     unused_rim_point=None, cancel=False):
        path, face, receiver = self.prepare(fixture)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        self.assertTrue(self.owner.start_sketch_surface_projection(), self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        panel = self.owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        mode.setCurrentIndex(mode.findData('closest'))
        self.assertEqual((session.source_id, session.target_id), (path.id, face.id))
        (key, edge), = named_surface_projection_curves(graph.results[path.id])
        self.click_world(tuple(edge.position_at(.2)))
        self.assertEqual(session.source, key, self.window.statusBar().currentMessage())
        self.click_world(hole_center)
        self.assertIsNone(session.face)
        self.assertFalse(session.preview_links)
        self.click_world((6.5, -4., 0.))
        self.assertEqual(session.face, 0, self.window.statusBar().currentMessage())
        self.assertIn(caption, self.window.statusBar().currentMessage())
        link = session.preview_link
        self.assertEqual(link['direction_mode'], expected_mode)
        witness = link[ELLIPTIC_SPLINE_WITNESS]
        ordered_owners = (witness['visits'] if 'visits' in witness else witness.get('ends'))
        self.assertEqual([entry[0] for entry in ordered_owners] if ordered_owners is not None else [witness['opening']],
                         [number for _, number in arc_positions] if ordered_owners is not None
                         else list(dict.fromkeys(number for _, number in arc_positions)))
        review = panel.findChild(SketchIntersectionReview)
        item = review.rows.topLevelItem(0)
        self.assertEqual(item.childCount(), count)
        row, = session.review_rows
        saw = []
        for index, number in arc_positions:
            arc = item.child(index)
            self.assertIn(f'Отверстие №{number}', arc.text(0))
            review.rows.scrollToItem(arc)
            QtTest.QTest.qWait(70)
            QtTest.QTest.mouseClick(review.rows.viewport(), QtCore.Qt.LeftButton,
                                    pos=review.rows.visualItemRect(arc).center())
            self.assertIs(review.rows.currentItem(), arc)
            self.assertEqual(session.highlighted_section, row.details[index].key)
            actor, = session.section_piece_actors[row.details[index].key]
            self.assertTrue(all(actor is not previous for previous in saw))
            saw.append(actor)
        if unused_rim_point is not None:
            self.assertIn('Начало сплайна', item.child(0).text(0))
            self.assertIn('Конец сплайна', item.child(count - 1).text(0))
            for index in range(1, count - 1):
                self.assertNotIn('Начало сплайна', item.child(index).text(0))
                self.assertNotIn('Конец сплайна', item.child(index).text(0))
            geometry, = session.preview_geometry
            for actor, (index, _) in zip(saw, arc_positions, strict=True):
                edge = geometry.edges[index][1]
                midpoint = tuple(edge.position_at(.5))
                self.assertLess(self.rendered_distance(actor, midpoint), .002)
                opposite = next(other for other in saw if other is not actor)
                self.assertGreater(self.rendered_distance(opposite, midpoint), .1)
            for detail in row.details:
                actor, = session.section_piece_actors[detail.key]
                self.assertGreater(self.rendered_distance(actor, unused_rim_point), .25)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        if cancel:
            preview_actors = tuple(session.preview)
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            self.assertFalse(session.section_piece_actors)
            self.assertTrue(all(not self.plotter.renderer.HasViewProp(actor) for actor in preview_actors))
            self.assertEqual(self.manager.history_edit_graph.to_data(), before)
            return
        self.capture()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        saved, = applied.feature_step(receiver.id).parameters['links']
        roles = ['projected'] * count
        for index, number in arc_positions:
            roles[index] = f'opening:{number}'
        self.assertEqual(saved['section_roles'], roles)
        self.assertEqual([edge.geom_type.name for _, edge in applied.results[receiver.id].linked_edges],
                         ['BEZIER' if role == 'projected' else 'CIRCLE' for role in roles])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
