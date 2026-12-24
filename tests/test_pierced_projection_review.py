"""Show separately selectable source, rim and straight boundary pieces."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection
from UI.model.sketch_segment_pierced_region import nearest_segment_on_pierced_polygon
from UI.model.sketch_spline_pierced_region import polygonal_opening_roles
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from test_sketch_eccentric_planar_region import disk_model
from test_sketch_segment_pierced_region import segment_model
from test_sketch_spline_pierced_region import support_face
from test_sketch_spline_region_closest import make_link


class PlanarOpeningReviewTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, graph, receiver, source, patch, repair_id=None, translate=str):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph, manager.history_edit_id = graph, receiver.id
        session = SketchSurfaceProjectionSession(manager, source.id, patch.id, lambda: ('closest', None),
                                                 repair_id=repair_id, translate=translate)
        self.addCleanup(session.close)
        return session

    def test_status_for_target_selection_limit_uses_the_real_shell_language(self):
        owner = SimpleNamespace(window=QtWidgets.QMainWindow())
        self.addCleanup(owner.window.close)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        graph, _, support, upper, source = disk_model('line')
        receiver = Feature.create('Receiving sketch', 'planar_sketch', {'entities': []}, upper.id)
        graph = graph.inserting(len(graph.features), [receiver])
        session = self.viewport(graph, receiver, source, support, translate=language.text)
        messages = []
        session.manager.status_callback = messages.append
        session.reset_selection()
        self.assertEqual(messages[-1], 'Выберите именованную кривую исходного эскиза.')
        session.source = next(iter(session.lines))
        session.multiple_faces = True
        session.faces = list(range(session.max_target_faces))
        before = (list(session.faces), session.manager.history_edit_graph.to_data())
        # Force the count guard before face geometry is inspected.
        with patch.object(session, '_picked_target', return_value=session.max_target_faces):
            self.assertFalse(session.apply())
            self.assertEqual(messages[-1], 'Для одной проекции можно выбрать не более 12 граней.')
            language.locale = 'English'
            self.assertFalse(session.apply())
            self.assertEqual(messages[-1], 'Select at most 12 target faces per projection.')
        self.assertEqual((session.faces, session.manager.history_edit_graph.to_data()), before)

    def test_native_preview_labels_both_holes_and_highlights_only_requested_piece(self):
        graph, _, patch, upper, source = disk_model('line')
        graph.edit(source.id, parameters={'points': {'a': [-11., 1.], 'b': [11., 1.]},
                                          'entities': [{'type': 'line', 'points': ['a', 'b']}]})
        receiver = Feature.create('Receiving sketch', 'planar_sketch', {'points': {}, 'entities': []}, upper.id)
        graph = graph.inserting(len(graph.features), [receiver])
        before = graph.to_data()
        session = self.viewport(graph, receiver, source, patch)
        review = SketchIntersectionReview(str, projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source = next(iter(session.lines))
        session.face = 0
        session._preview_faces((0,))
        item = review.rows.topLevelItem(0)
        self.assertEqual(item.childCount(), 7)
        self.assertIn('Outer circular boundary', item.child(0).text(0))
        self.assertIn('Projected source curve', item.child(1).text(0))
        self.assertIn('Circular opening 1', item.child(2).text(0))
        self.assertIn('Circular opening 2', item.child(4).text(0))
        self.assertIn('Outer circular boundary', item.child(6).text(0))
        self.assertNotIn('opening:', ' '.join(item.child(i).text(0) for i in range(item.childCount())))
        keys = [item.child(i).data(0, QtCore.Qt.UserRole) for i in range(item.childCount())]
        actors = [session.section_piece_actors[key][0] for key in keys]
        self.assertEqual(actors[0].GetProperty().GetColor(), actors[6].GetProperty().GetColor())
        self.assertNotEqual(actors[2].GetProperty().GetColor(), actors[4].GetProperty().GetColor())
        item.setExpanded(True)
        review.rows.setCurrentItem(item.child(4))
        self.assertEqual(session.highlighted_section, keys[4])
        self.assertEqual(actors[4].GetProperty().GetOpacity(), 1.)
        self.assertTrue(all(actor.GetProperty().GetOpacity() < .5 for i, actor in enumerate(actors) if i != 4))
        count_without_guides = len(session.preview)
        session.set_closest_guides(True)
        self.assertEqual(len(session.preview), count_without_guides + 2)
        self.assertEqual(session.highlighted_section, keys[4])
        self.assertEqual(review.rows.currentItem().data(0, QtCore.Qt.UserRole), keys[4])
        actors = [session.section_piece_actors[key][0] for key in keys]
        self.assertTrue(all(actor.GetProperty().GetOpacity() < .5 for i, actor in enumerate(actors) if i != 4))
        review.clear.click()
        self.assertIsNone(session.highlighted_section)
        self.assertTrue(all(actor.GetProperty().GetOpacity() == 1. for actor in actors))
        self.assertEqual(graph.to_data(), before)
        session.clear_preview()
        self.assertEqual(review.rows.topLevelItemCount(), 0)
        self.assertFalse(session.section_piece_actors)

    def test_repair_does_not_accept_same_type_path_from_the_wrong_opening(self):
        graph, _, patch, upper, source = disk_model('line')
        graph.edit(source.id, parameters={
            'points': {'a': [-6., 1.], 'b': [-.4, 1.], 'c': [.4, 1.], 'd': [6., 1.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}],
        })
        from UI.model.project_to_surface import make_surface_projection, named_surface_projection_lines
        original_sketch = graph.results[source.id]
        choices = dict(named_surface_projection_lines(original_sketch))
        left = min(choices, key=lambda name: choices[name].center().X)
        right = next(name for name in choices if name != left)
        link, _ = make_surface_projection(source.id, original_sketch, left, patch.id, graph.results[patch.id],
                                          0, None, closest=True)
        receiver = Feature.create('Receiving sketch', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, upper.id)
        graph = graph.inserting(len(graph.features), [receiver])
        before = graph.to_data()
        session = self.viewport(graph, receiver, source, patch, repair_id=link['id'])
        session.source = right
        with self.assertRaisesRegex(ValueError, 'original round boundary roles'):
            session._build_link(0, graph, 'closest', None)
        session.source = left
        rebuilt, _ = session._build_link(0, graph, 'closest', None)
        self.assertEqual(rebuilt['section_roles'], link['section_roles'])
        self.assertEqual(graph.to_data(), before)

    def test_round_and_straight_opening_branches_keep_separate_roles(self):
        rectangular_hole = cad.Wire.make_polygon(((8., 3., 0.), (11., 3., 0.), (11., 6., 0.), (8., 6., 0.)),
                                                 close=True)
        face = support_face(extra=(rectangular_hole,))
        edge = cad.Edge.make_line((1., 3.4, 4.), (11.8, 3.4, 4.))
        # Sweep from above a straight hole's lower edge to a point below
        # it; the interval inside the hole must use only one straight rim.
        tangent = cad.Edge.make_line((8.7, 3.45, 4.), (10.3, 3.45, 4.))
        projected = nearest_segment_on_pierced_polygon(tangent, face)
        self.assertEqual(polygonal_opening_roles(face, [e for _, e in projected.edges]), ['polygon'])
        restricted = cad.Edge.make_line(edge.position_at(0.), edge.position_at(.55))
        rounded = nearest_segment_on_pierced_polygon(restricted, face)
        roles = polygonal_opening_roles(face, [e for _, e in rounded.edges])
        self.assertEqual((roles[0], roles[-1]), ('projected', 'projected'))
        self.assertTrue(roles[1].startswith('opening:'))

    def test_polygon_archive_does_not_allow_a_missing_role_record(self):
        graph, _, patch, _, source = segment_model()
        link, _ = make_link(graph, source, patch)
        self.assertTrue(link['section_roles'][1].startswith('opening:'))
        bad = {name: value for name, value in link.items() if name != 'section_roles'}
        with self.assertRaisesRegex(ValueError, 'boundary roles'):
            rebuild_surface_projection(bad, graph.results[source.id], graph.results[patch.id], None)
