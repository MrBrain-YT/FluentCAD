"""Cone angular/meridian corner plateaus retain direction without zero-length edges."""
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
from test_round_face_modifications import _frozen
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cone_closest import source_arc
from test_tilted_ellipse_cylinder_closest import COS, MAJOR, NORMAL
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    make_surface_projection, named_surface_projection_curves, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_SECTOR_CORNERS, TILTED_ELLIPSE_CONE_SECTOR_CORNERS_ARCHIVE,
    closest_tilted_ellipse_on_cone_sector_corners, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    stock = _frozen(cad.Solid.make_cone(6., 9., 5., angle=100.))
    datum = Feature.create('Source plane', 'datum_plane', {
        'origin': [0., 0., 'altitude'], 'x_dir': list(MAJOR), 'normal': list(NORMAL),
    })
    sketch = Feature.create('Tilted source ellipse', 'planar_sketch', {'points': {'c': [0., 0.]}, 'entities': [{
        'type': 'ellipse', 'center': 'c', 'radius_x': 5./COS, 'radius_y': 5.,
        'rotation': 0., 'is_closed': False, 'start_angle': 340., 'end_angle': 510.,
    }]}, datum.id)
    receiver = Feature.create('Finite conical corner path', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([stock, datum, sketch, receiver], {'altitude': 3.9})
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CONE)
    key, _ = named_surface_projection_curves(graph.results[sketch.id])[0]
    return graph, stock, sketch, receiver, key, index


class TiltedConeSectorCornerTest(TestCase):
    def assert_nearest_including_constant_ends(self, source, face, path, plateaus):
        self.assertTrue(all(edge.length > 1.e-7 for edge in path.edges))
        topology = cad.Wire(path.edges)
        self.assertTrue(topology.is_valid)
        self.assertFalse(topology.is_closed)
        surface = BRepAdaptor_Surface(face.wrapped, True)
        for insert, role in plateaus:
            a = surface.FirstUParameter() if role.startswith('start-') else surface.LastUParameter()
            v = surface.FirstVParameter() if role.endswith('-bottom') else surface.LastVParameter()
            wanted = cad.Vector(surface.Value(a, v).Coord())
            point = at_fraction(path.edges[0], 0.) if not insert else at_fraction(path.edges[insert-1], 1.)
            self.assertLess((wanted-point).length, 2.e-7)
        for i in range(65):
            point = cad.Vertex(*at_fraction(source, i/64))
            self.assertAlmostEqual(face.distance_to(point), topology.distance_to(point), places=7)

    def test_two_constant_endpoints_three_positive_native_pieces_and_world_reverse(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                solid = cad.Solid.make_cone(6., 9., 5., angle=100.)
                raw = source_arc(340., 150., z=3.9)
                face = next(f for f in solid.faces() if f.geom_type == cad.GeomType.CONE)
                if reverse:
                    pose = cad.Pos(19., 3., -15.) * cad.Rot(-23., 46., 15.)
                    raw, face = raw.reversed().moved(pose), face.moved(pose)
                self.assertEqual(tilted_ellipse_cone_mode(raw, face), TILTED_ELLIPSE_CONE_SECTOR_CORNERS)
                path, plateaus = closest_tilted_ellipse_on_cone_sector_corners(raw, face)
                self.assertEqual(plateaus, ((0, 'start-bottom'), (3, 'end-top')) if reverse
                                 else ((0, 'end-top'), (3, 'start-bottom')))
                types = [cad.GeomType.CIRCLE, cad.GeomType.BSPLINE, cad.GeomType.LINE]
                self.assertEqual([edge.geom_type for edge in path.edges], types[::-1] if reverse else types)
                self.assertGreater(path.pieces[0].domain[0], 0.)
                self.assertLess(path.pieces[-1].domain[1], 1.)
                self.assert_nearest_including_constant_ends(raw, face, path, plateaus)

    def test_single_corner_no_corner_and_angular_gap_cases_are_distinct(self):
        face = next(f for f in cad.Solid.make_cone(6., 9., 5., angle=100.).faces() if f.geom_type == cad.GeomType.CONE)
        raw = source_arc(340., 150., z=2.5)
        path, corners = closest_tilted_ellipse_on_cone_sector_corners(raw, face)
        self.assertEqual(path.roles, ('end-middle', 'inside-middle', 'start-middle'))
        self.assertEqual(corners, ((3, 'start-bottom'),))
        self.assert_nearest_including_constant_ends(raw, face, path, corners)
        full_height = next(f for f in cad.Solid.make_cone(6., 9., 18., angle=100.).faces() if f.geom_type == cad.GeomType.CONE)
        with self.assertRaisesRegex(ValueError, 'distinct corner plateau'):
            closest_tilted_ellipse_on_cone_sector_corners(source_arc(340., 110.), full_height)
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_tilted_ellipse_on_cone_sector_corners(source_arc(75., 15.), face)

    def test_archived_corner_plateaus_and_piece_names_are_pinned_to_the_source(self):
        graph, stock, sketch, receiver, key, index = design()
        link, geometry = make_surface_projection(sketch.id, graph.results[sketch.id], key, stock.id,
                                                 graph.results[stock.id], index, graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_CORNERS)
        self.assertEqual(link['section_corner_roles'], [[0, 'end-top'], [3, 'start-bottom']])
        self.assertEqual(link['section_topology'][0]['types'], ['CIRCLE', 'BSPLINE', 'LINE'])
        with self.assertRaisesRegex(ValueError, 'cone corner plateaus'):
            validate_surface_projection({**link, 'section_corner_roles': [[0, 'end-top'], [0, 'start-bottom']]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact angular and axial cone corners.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_SECTOR_CORNERS_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        names = [name for name, _ in geometry.edges]
        opened.set_parameters({'altitude': 2.5})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
        self.assertIn('corner plateaus', opened.link_issues[receiver.id][link['id']])
        opened.set_parameters({'altitude': 4.3})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
        self.assertNotAlmostEqual(opened.results[receiver.id].linked_edges[0][1].length, geometry.edges[0][1].length)

    def test_native_russian_review_applies_only_positive_pieces_and_one_undo(self):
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
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_CORNERS)
        self.assertEqual(pending['section_corner_roles'], [[0, 'end-top'], [3, 'start-bottom']])
        actual, = session.preview_geometry
        self.assertEqual(len(actual.edges), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        for button in (panel.apply_button, panel.done_button):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
