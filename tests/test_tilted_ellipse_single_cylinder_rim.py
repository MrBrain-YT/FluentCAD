"""One exact top or bottom rim, pinned separately from mixed side paths."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cylinder_closest import ellipse
from test_tilted_ellipse_cylinder_rims import band, model
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_LOWER_RIM_CLOSEST, TILTED_ELLIPSE_SINGLE_RIM_ARCHIVE, TILTED_ELLIPSE_UPPER_RIM_CLOSEST,
    closest_tilted_ellipse_single_rim,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    graph, stock, sketch, receiver, key, index = model()
    datum = graph.feature_step(sketch.input_id)
    graph.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 10.]})
    return graph, stock, sketch, receiver, key, index


class TiltedEllipseSingleRimTest(TestCase):
    def assert_locus(self, raw, image, face, z, *, pose=cad.Location()):
        inverse = pose.inverse()
        self.assertEqual(image.geom_type, cad.GeomType.CIRCLE)
        self.assertEqual(image.is_closed, raw.is_closed)
        self.assertEqual(image.is_forward, raw.is_forward)
        for t in (0., .14, .36, .51, .79, 1.):
            p, q = (cad.Vertex(*at_fraction(edge, t)).moved(inverse).center() for edge in (raw, image))
            expected = cad.Vector(p.X * .6, p.Y * .6, z)
            self.assertLess((q - expected).length, 1.e-7)
            self.assertAlmostEqual(face.distance_to(cad.Vertex(*at_fraction(raw, t))), (p - q).length, places=7)
        expected_arc = math.tau * 3. if raw.is_closed else math.radians(305. - 28.) * 3.
        self.assertAlmostEqual(image.length, expected_arc, places=7)

    def test_exact_open_and_closed_on_both_rims_with_reverse_and_world_pose(self):
        pose = cad.Pos(9., 7., -4.) * cad.Rot(23., -19., 54.)
        for center, rim, mode in ((10., 5., TILTED_ELLIPSE_UPPER_RIM_CLOSEST),
                                  (-8., 0., TILTED_ELLIPSE_LOWER_RIM_CLOSEST)):
            for full in (False, True):
                with self.subTest(center=center, full=full):
                    face = band()
                    original = ellipse(z=center, full=full)
                    self.assert_locus(original, closest_tilted_ellipse_single_rim(original, face, mode=mode), face, rim)
                    reverse, moved = original.reversed().moved(pose), face.moved(pose)
                    self.assert_locus(reverse, closest_tilted_ellipse_single_rim(reverse, moved, mode=mode),
                                      moved, rim, pose=pose)

    def test_link_does_not_silently_switch_to_other_rim_or_side_after_reopen(self):
        graph, stock, sketch, receiver, key, index = fixture()
        source, target = graph.results[sketch.id], graph.results[stock.id]
        link, geometry = make_surface_projection(sketch.id, source, key, stock.id, target, index,
                                                 graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_UPPER_RIM_CLOSEST)
        name, image = geometry.edges[0]
        self.assertEqual(image.geom_type, cad.GeomType.CIRCLE)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse on upper rim.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_SINGLE_RIM_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'height': 6.})
        current, current_edge = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(current, name)
        self.assertAlmostEqual(current_edge.position_at(0.).Z, 5.5, places=7)
        datum = opened.feature_step(sketch.input_id)
        native = datum.parameters
        opened.edit(datum.id, parameters={**native, 'origin': [0., 0., -8.]})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        current_source = opened.results[sketch.id]
        old_face = opened.results[stock.id]
        fresh, _ = make_surface_projection(sketch.id, current_source, key, stock.id, old_face, index,
                                           opened.body_names[stock.id], closest=True)
        self.assertEqual(fresh['direction_mode'], TILTED_ELLIPSE_LOWER_RIM_CLOSEST)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original axial rim'):
            make_surface_projection(sketch.id, current_source, key, stock.id, old_face, index,
                                    opened.body_names[stock.id], closest=True,
                                    preserve_tilted_single_rim=TILTED_ELLIPSE_UPPER_RIM_CLOSEST)
        opened.edit(datum.id, parameters=native)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_interior_and_mixed_arcs_do_not_enter_single_rim_mode(self):
        for center in (1., 2.):
            with self.subTest(center=center), self.assertRaisesRegex(ValueError, 'one axial cylinder rim'):
                closest_tilted_ellipse_single_rim(ellipse(z=center), band(), mode=TILTED_ELLIPSE_UPPER_RIM_CLOSEST)

    def test_native_panel_review_applies_one_exact_rim_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()

        def choose(kind, title, *, allowed):
            selected = sketch.id if kind == 'sketch_curve' else stock.id
            self.assertIn(selected, allowed)
            return selected

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        pending, = session.preview_links
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_UPPER_RIM_CLOSEST)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        changed = manager.history_edit_graph
        self.assertEqual(changed.results[receiver.id].linked_edges[0][1].geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
