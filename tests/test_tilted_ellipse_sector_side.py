"""Native angular side clamps on a finite cylinder: one line and one exact ellipse."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cylinder_sector import ellipse, fixture, side, stock
from UI.model.project_to_surface import (
    make_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, TILTED_ELLIPSE_SECTOR_SIDE_ARCHIVE, TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST,
    closest_tilted_ellipse_sector_side,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def model():
    graph, support, sketch, receiver, key, index = fixture()
    graph.set_parameters({**graph.parameters, 'start': 18., 'end': 100.})
    return graph, support, sketch, receiver, key, index


class TiltedEllipseSectorSideTest(TestCase):
    def assert_locus(self, raw, face, path):
        chart = BRepAdaptor_Surface(face.wrapped, True)
        low, high = chart.FirstUParameter(), chart.LastUParameter()
        frame = chart.Cylinder().Position()
        center = cad.Vector(frame.Location().Coord())
        axis = cad.Vector(frame.Direction().Coord())
        x, y = cad.Vector(frame.XDirection().Coord()), cad.Vector(frame.YDirection().Coord())

        self.assertTrue(cad.Wire(path.edges).is_valid)
        for part in path.pieces:
            a, b = part.domain
            for t in (0., .14, .31, .49, .78, 1.):
                raw_point = at_fraction(raw, a + (b - a) * t)
                vector = raw_point - center
                theta = math.atan2(vector.dot(y), vector.dot(x))
                theta += round((.5 * (low + high) - theta) / math.tau) * math.tau
                h = vector.dot(axis)
                foot = cad.Vector(chart.Value(min(high, max(low, theta)), h).Coord())
                self.assertLess(part.edge.distance_to(cad.Vertex(*foot)), 1.e-7)
                self.assertAlmostEqual(face.distance_to(cad.Vertex(*raw_point)), (foot - raw_point).length, places=7)

    def test_exact_finite_generator_clamp_and_ellipse_on_both_angular_boundaries(self):
        for start, end, roles in ((18., 100., ('end-middle', 'inside-middle')),
                                  (70., 170., ('inside-middle', 'start-middle'))):
            with self.subTest(roles=roles):
                face, source = side(stock()), ellipse(start, end)
                path = closest_tilted_ellipse_sector_side(source, face)
                self.assertEqual(path.roles, roles)
                self.assertEqual(tuple(edge.geom_type.name for edge in path.edges),
                                 tuple('ELLIPSE' if role == 'inside-middle' else 'LINE' for role in roles))
                self.assert_locus(source, face, path)
                pose = cad.Pos(5., -7., 13.) * cad.Rot(-13., 23., 67.)
                reverse, moved = source.reversed().moved(pose), face.moved(pose)
                reversed_path = closest_tilted_ellipse_sector_side(reverse, moved)
                self.assertEqual(reversed_path.roles, roles[::-1])
                self.assert_locus(reverse, moved, reversed_path)
        path = closest_tilted_ellipse_sector_side(ellipse(18., 100.), side(stock()))
        self.assertAlmostEqual(path.pieces[0].domain[1], (30. - 18.) / (100. - 18.), places=9)
        self.assertAlmostEqual(path.edges[0].length, .3321679300524849, places=8)
        self.assertAlmostEqual(path.edges[1].length, 5.494261367821662, places=8)

    def test_pinned_mode_keeps_angular_boundary_identity_and_refuses_new_ties_and_crossings(self):
        face = side(stock())
        for arc, message in ((ellipse(18., 170.), 'exactly one'),
                             (ellipse(18., 300.), 'ambiguous'),
                             (ellipse(38., 125.), 'exactly one'),
                             (ellipse(18., 100., z=6.9), 'axial cylinder band')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                closest_tilted_ellipse_sector_side(arc, face)

    def test_native_graph_archive_keeps_two_names_and_stales_on_turn_back_inside(self):
        graph, support, sketch, receiver, key, index = model()
        source, target = graph.results[sketch.id], graph.results[support.id]
        link, geometry = make_surface_projection(sketch.id, source, key, support.id, target, index,
                                                 graph.body_names[support.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST)
        self.assertEqual(link['section_roles'], ['end-middle', 'inside-middle'])
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['LINE', 'ELLIPSE']}])
        with self.assertRaisesRegex(ValueError, 'side topology'):
            validate_surface_projection({**link, 'section_roles': ['inside-middle', 'end-middle']})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse across one sector side.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_SECTOR_SIDE_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        baseline = dict(opened.parameters)
        opened.set_parameters({**baseline, 'start': 38.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        current_source, current_target = opened.results[sketch.id], opened.results[support.id]
        fresh, _ = make_surface_projection(sketch.id, current_source, key, support.id, current_target, index,
                                          opened.body_names[support.id], closest=True)
        self.assertEqual(fresh['direction_mode'], TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            make_surface_projection(sketch.id, current_source, key, support.id, current_target, index,
                                    opened.body_names[support.id], closest=True, preserve_tilted_ellipse_sector_side=True)
        opened.set_parameters(baseline)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges),
                         tuple(name for name, _ in geometry.edges))

    def test_native_project_panel_applies_one_two_piece_path_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, support, sketch, receiver, key, index = model()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()

        def choose(kind, title, *, allowed):
            selected = sketch.id if kind == 'sketch_curve' else support.id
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
        row, = session.review_rows
        self.assertEqual(row.pieces, 2)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        current = manager.history_edit_graph
        link, = current.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST)
        self.assertEqual(link['section_roles'], ['end-middle', 'inside-middle'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
