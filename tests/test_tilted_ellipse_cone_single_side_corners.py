"""One conical generator may include finite constant endpoint intervals."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_sector as sector_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cone_closest import source_arc
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_START_SIDE_CORNERS, TILTED_ELLIPSE_CONE_END_SIDE_CORNERS,
    TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNERS_ARCHIVE,
    closest_tilted_ellipse_on_cone_sector_corners, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    return sector_fixture.design(altitude=10.3, height=1.5, begin=95., end=165.)


class TiltedConeSingleSideCornerTest(TestCase):
    def assert_nearest_trimmed_generator(self, face, source, mode, corners):
        self.assertEqual(tilted_ellipse_cone_mode(source, face), mode)
        path, witnesses = closest_tilted_ellipse_on_cone_sector_corners(source, face, mode=mode)
        self.assertEqual(witnesses, corners)
        generator, = path.edges
        self.assertEqual(generator.geom_type, cad.GeomType.LINE)
        self.assertGreater(generator.length, .05)
        native = BRepAdaptor_Surface(face.wrapped, True)
        for slot, role in witnesses:
            u = native.FirstUParameter() if role.startswith('start-') else native.LastUParameter()
            v = native.FirstVParameter() if role.endswith('-bottom') else native.LastVParameter()
            actual = at_fraction(generator, slot)
            self.assertLess((actual-cad.Vector(native.Value(u, v).Coord())).length, 2.e-7)
        for k in range(49):
            vertex = cad.Vertex(*at_fraction(source, k/48))
            self.assertAlmostEqual(face.distance_to(vertex), generator.distance_to(vertex), places=7)

    def test_clamped_start_side_and_end_side_include_only_true_nearest_geometry(self):
        for height, z, begin, end, mode, marks in (
                (1.5, 10.3, 95., 165., TILTED_ELLIPSE_CONE_START_SIDE_CORNERS, ((0, 'start-top'), (1, 'start-bottom'))),
                (5., 3.9, 95., 165., TILTED_ELLIPSE_CONE_START_SIDE_CORNERS, ((1, 'start-bottom'),)),
                (1.5, 4., 295., 342., TILTED_ELLIPSE_CONE_END_SIDE_CORNERS, ((0, 'end-bottom'),)),
                (1.5, 6.5, 295., 342., TILTED_ELLIPSE_CONE_END_SIDE_CORNERS, ((1, 'end-top'),))):
            with self.subTest(height=height, altitude=z):
                face = next(f for f in cad.Solid.make_cone(6., 9., height, angle=100.).faces()
                            if f.geom_type == cad.GeomType.CONE)
                source = source_arc(begin, end, z=z)
                self.assert_nearest_trimmed_generator(face, source, mode, marks)
                pose = cad.Pos(7., -18., 11.) * cad.Rot(-13., 41., 12.)
                self.assert_nearest_trimmed_generator(face.moved(pose), source.reversed().moved(pose), mode,
                                                      tuple((1-slot, role) for slot, role in reversed(marks)))

    def test_archive_preserves_two_corner_markers_and_refuses_missing_plateau(self):
        graph, stock, sketch, receiver, key, index = design()
        link, geometry = make_surface_projection(sketch.id, graph.results[sketch.id], key, stock.id,
                                                 graph.results[stock.id], index, graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_START_SIDE_CORNERS)
        self.assertEqual(link['section_corner_roles'], [[0, 'start-top'], [1, 'start-bottom']])
        self.assertEqual(link['section_topology'][0]['types'], ['LINE'])
        with self.assertRaisesRegex(ValueError, 'generator with endpoint corners'):
            validate_surface_projection({**link, 'section_corner_roles': [[0, 'start-top'], [1, 'end-bottom']]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Clipped conical generator.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],
                                 TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNERS_ARCHIVE)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'altitude': 9.5})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        name, cached = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        self.assertAlmostEqual(cached.length, geometry.edges[0][1].length, places=7)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_native_russian_corner_review_commits_one_positive_line_and_undoes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.choose_sketch_link_source = lambda kind, title, allowed: sketch.id if kind == 'sketch_curve' else stock.id
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()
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
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_START_SIDE_CORNERS)
        self.assertEqual(pending['section_corner_roles'], [[0, 'start-top'], [1, 'start-bottom']])
        actual, = session.preview_geometry
        self.assertEqual(len(actual.edges), 1)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        for button in (panel.apply_button, panel.done_button):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
