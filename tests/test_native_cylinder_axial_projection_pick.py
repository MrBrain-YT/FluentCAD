"""Russian review exposes original physical rims for a native X11 cylinder pick."""
from math import cos, radians, sin
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cylinder_axial_projection_link import CYLINDER_AXIAL_RIM_WITNESS
from UI.model.project_to_surface import named_surface_projection_lines
from test_cylinder_axial_projection_link import design
import test_native_cylinder_arc_clamp_pick as native


class NativeCylinderAxialProjectionPickTest(TestCase):
    setUp = native.NativeCylinderArcClampPickTest.setUp
    cleanup_sketch = native.NativeCylinderArcClampPickTest.cleanup_sketch
    click_world = native.NativeCylinderArcClampPickTest.click_world
    click_row = native.NativeCylinderArcClampPickTest.click_row
    choose = native.NativeCylinderArcClampPickTest.choose

    def test_native_rim_review_tracks_parent_and_piece_without_committing(self):
        graph, stock, source, receiver, _, _, _ = design(120.)
        graph.edit(receiver.id, parameters={'entities': []})
        self.window.resize(1220, 850)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(22., 19., 19.), (1., 1., 4.5), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        self.owner.choose_sketch_link_source = lambda kind, _title, allowed=None: self.choose(
            stock.id if kind == 'projection_face' else source.id, allowed)
        (key, edge), = named_surface_projection_lines(graph.results[source.id])
        face_index, = (i for i, face in enumerate(graph.results[stock.id].faces())
                       if face.geom_type == cad.GeomType.CYLINDER)
        self.assertTrue(self.owner.start_sketch_surface_projection(), self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        panel = self.owner.sketch_modifier_panel
        control = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        control.setCurrentIndex(control.findData('closest'))
        self.click_world(tuple(edge.position_at(.30)))
        self.assertEqual(session.source, key, self.window.statusBar().currentMessage())
        phi = radians(64.)
        self.click_world((5.*cos(phi), 5.*sin(phi), 4.))
        self.assertEqual(session.face, face_index, self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
        link, = session.preview_links
        self.assertIn(CYLINDER_AXIAL_RIM_WITNESS, link)
        self.assertFalse(session.axial_rim_actors)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        row = self.click_row(review, 0)
        self.assertIn('исходными кромками', row.text(0))
        self.assertTrue(row.isExpanded())
        self.assertEqual(row.childCount(), 3)
        camera = self.plotter.camera_position
        self.assert_rims(session, (0., 8.))
        for index, text, heights in (
                (0, 'Исходная нижняя кромка', (0.,)),
                (1, 'Внутри грани', ()),
                (2, 'Исходная верхняя кромка', (8.,))):
            child = row.child(index)
            self.assertIn(text, child.text(0))
            review.rows.scrollToItem(child)
            QtTest.QTest.qWait(35)
            QtTest.QTest.mouseClick(review.rows.viewport(), QtCore.Qt.LeftButton,
                                    pos=review.rows.visualItemRect(child).center())
            self.assertIs(review.rows.currentItem(), child)
            self.assert_rims(session, heights)
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.axial_rim_actors)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def assert_rims(self, session, heights):
        self.assertEqual(len(session.axial_rim_actors), len(heights))
        for actor, height in zip(session.axial_rim_actors, heights, strict=True):
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            points = actor.mapper.dataset.points
            self.assertGreater(len(points), 5)
            self.assertTrue(all(abs(p[2] - height) < 1.e-6 for p in points))
            self.assertTrue(all(abs(p[0]**2 + p[1]**2 - 25.) < 1.e-4 for p in points))
