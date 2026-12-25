"""Cone side clamps use the true finite generator, not the original radial depth."""
import json
from math import atan2, tau
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_closest as cone_fixture
import test_tilted_ellipse_cone_sector as sector_fixture
from test_sketch_exact_orthographic import at_fraction
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_SECTOR_SIDES, TILTED_ELLIPSE_CONE_SECTOR_SIDES_ARCHIVE,
    closest_tilted_ellipse_on_cone_sector_sides, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, both=False):
    graph, stock, sketch, receiver, key, index = sector_fixture.design()
    graph.set_parameters({**graph.parameters, 'arc_begin': 340., 'arc_end': 470. if both else 430.})
    return graph, stock, sketch, receiver, key, index


class TiltedConeSectorSidesTest(TestCase):
    def assert_true_closest(self, raw, face, path):
        surface = BRepAdaptor_Surface(face.wrapped, True)
        cone = surface.Cone()
        origin = cad.Vector(cone.Location().Coord())
        x, y = (cad.Vector(direction.Coord()) for direction in (
            cone.Position().XDirection(), cone.Position().YDirection()))
        low, high = surface.FirstUParameter(), surface.LastUParameter()
        middle = (low+high)*.5
        for part in path.pieces:
            a, b = part.domain
            lengths = []
            for t in (0., .09, .23, .42, .69, .84, 1.):
                raw_point = at_fraction(raw, a+(b-a)*t)
                relative = raw_point-origin
                raw_angle = atan2(relative.dot(y), relative.dot(x))
                lifted = raw_angle+tau*round((middle-raw_angle)/tau)
                u = min(high, max(low, lifted))
                anchor = cad.Vector(surface.Value(u, 0.).Coord())
                tangent = (cad.Vector(surface.Value(u, 1.).Coord())-anchor).normalized()
                station = (raw_point-anchor).dot(tangent)
                self.assertGreater(station, surface.FirstVParameter())
                self.assertLess(station, surface.LastVParameter())
                q = anchor+tangent*station
                self.assertAlmostEqual(face.distance_to(cad.Vertex(*raw_point)), (q-raw_point).length, places=7)
                self.assertLess(part.edge.distance_to(cad.Vertex(*q)), 2.e-7)
                if t in (0., 1.):
                    self.assertLess((q-at_fraction(part.edge, t)).length, 2.e-7)
                    lengths.append(q)
            if part.role != 'inside-middle':
                self.assertAlmostEqual(part.edge.length, (lengths[1]-lengths[0]).length, places=7)

    def test_exact_one_and_two_angular_side_pieces_with_signed_slope_and_reverse(self):
        for end, roles in ((70., ('end-middle', 'inside-middle')),
                           (110., ('end-middle', 'inside-middle', 'start-middle'))):
            for radii in ((6., 9.), (9., 6.)):
                for reverse in (False, True):
                    with self.subTest(end=end, radii=radii, reverse=reverse):
                        source = cone_fixture.source_arc(340., end)
                        face = cone_fixture.conical_face(*radii, angle=100.)
                        if reverse:
                            pose = cad.Pos(13., -8., 7.) * cad.Rot(23., -12., 16.)
                            source, face = source.reversed().moved(pose), face.moved(pose)
                        self.assertEqual(tilted_ellipse_cone_mode(source, face), TILTED_ELLIPSE_CONE_SECTOR_SIDES)
                        path = closest_tilted_ellipse_on_cone_sector_sides(source, face)
                        self.assertEqual(path.roles, roles[::-1] if reverse else roles)
                        self.assertEqual(tuple(edge.geom_type for edge in path.edges), tuple(
                            cad.GeomType.BSPLINE if role == 'inside-middle' else cad.GeomType.LINE for role in path.roles))
                        self.assert_true_closest(source, face, path)

    def test_gap_tie_touch_and_combined_rim_are_refused_in_side_only_mode(self):
        face = cone_fixture.conical_face(angle=100.)
        fixtures = ((cone_fixture.source_arc(75., 15.), 'ambiguous between'),
                    (cone_fixture.source_arc(350., 70.), 'ambiguous conical side transition'),
                    (cone_fixture.source_arc(340., 110., z=-2.), 'also reaches a finite meridian rim'))
        for source, error in fixtures:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                closest_tilted_ellipse_on_cone_sector_sides(source, face)

    def test_archive_has_one_source_clock_uses_actual_side_topology_and_recovers_after_role_change(self):
        graph, stock, sketch, receiver, key, index = design(both=True)
        args = sketch.id, graph.results[sketch.id], key, stock.id, graph.results[stock.id], index, graph.body_names[stock.id]
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_SIDES)
        self.assertEqual(link['section_roles'], ['end-middle', 'inside-middle', 'start-middle'])
        self.assertEqual(link['section_topology'][0]['types'], ['LINE', 'BSPLINE', 'LINE'])
        with self.assertRaisesRegex(ValueError, 'tilted conical angular side'):
            validate_surface_projection({**link, 'section_roles': ['inside-middle', 'end-middle', 'start-middle']})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact conical generators.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_SECTOR_SIDES_ARCHIVE)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'arc_end': 432.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
        opened.set_parameters({**params, 'arc_end': 464.})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
        self.assertNotAlmostEqual(opened.results[receiver.id].linked_edges[-1][1].length, geometry.edges[-1][1].length)

    def test_native_russian_review_uses_three_exact_pieces_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = design(both=True)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.choose_sketch_link_source = lambda kind, title, allowed: sketch.id if kind == 'sketch_curve' else stock.id
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        baseline = manager.history_edit_graph.to_data()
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
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_SIDES)
        self.assertEqual(pending['section_topology'][0]['types'], ['LINE', 'BSPLINE', 'LINE'])
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        for button in (panel.apply_button, panel.done_button):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
