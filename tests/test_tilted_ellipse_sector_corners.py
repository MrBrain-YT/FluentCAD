"""Exact simultaneous angle/height cylinder-sector clamps include constant corner feet."""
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
from test_tilted_ellipse_cylinder_sector import ellipse, side
from test_tilted_ellipse_sector_axial_rims import stock, model
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_SECTOR_CORNERS_ARCHIVE, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
    closest_tilted_ellipse_sector_corners,
)
from UI.model.snapshot import load_snapshot, save_snapshot


CORNERS = ((0, 'end-top'), (3, 'start-bottom'))


def fixture():
    graph, support, sketch, receiver, key, index = model()
    graph.set_parameters({**graph.parameters, 'start': 18., 'end': 170.})
    datum = graph.feature_step(sketch.input_id)
    graph.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 3.5]})
    return graph, support, sketch, receiver, key, index


class TiltedEllipseSectorCornersTest(TestCase):
    def assert_locus(self, raw, face, path, *, corner_slots):
        chart = BRepAdaptor_Surface(face.wrapped, True)
        low, high = chart.FirstUParameter(), chart.LastUParameter()
        frame = chart.Cylinder().Position()
        center = cad.Vector(frame.Location().Coord())
        axis = cad.Vector(frame.Direction().Coord())
        x, y = cad.Vector(frame.XDirection().Coord()), cad.Vector(frame.YDirection().Coord())
        wire = cad.Wire(path.edges)
        self.assertTrue(wire.is_valid)
        self.assertFalse(wire.is_closed)

        def foot(t):
            raw_point = at_fraction(raw, t)
            vector = raw_point - center
            theta = math.atan2(vector.dot(y), vector.dot(x))
            theta += round((.5 * (low + high) - theta) / math.tau) * math.tau
            z = min(chart.LastVParameter(), max(chart.FirstVParameter(), vector.dot(axis)))
            expected = cad.Vector(chart.Value(min(high, max(low, theta)), z).Coord())
            self.assertAlmostEqual(face.distance_to(cad.Vertex(*raw_point)), (expected - raw_point).length, places=7)
            return expected

        for piece in path.pieces:
            a, b = piece.domain
            for t in (a, .75 * a + .25 * b, .5 * (a + b), b):
                self.assertLess(piece.edge.distance_to(cad.Vertex(*foot(t))), 1.e-7)
        for slot, _ in corner_slots:
            lo = 0. if slot == 0 else path.pieces[slot - 1].domain[1]
            hi = 1. if slot == len(path.pieces) else path.pieces[slot].domain[0]
            self.assertGreater(hi - lo, .001)
            for t in (lo, .75 * lo + .25 * hi, .5 * (lo + hi), hi):
                self.assertLess((foot(t) - foot(lo)).length, 1.e-7)
            if slot < len(path.pieces):
                self.assertLess((foot(lo) - path.pieces[slot].edge.position_at(0.)).length, 1.e-7)
            else:
                self.assertLess((foot(hi) - path.pieces[-1].edge.position_at(1.)).length, 1.e-7)

    def test_exact_native_corner_plateaus_and_varied_nonconstant_sequences(self):
        for height, roles, types, length in (
                (1.5, ['end-middle', 'inside-middle', 'inside-bottom'], ['LINE', 'ELLIPSE', 'CIRCLE'],
                 8.62361877635933),
                (2., ['inside-top', 'inside-middle', 'inside-bottom'], ['CIRCLE', 'ELLIPSE', 'CIRCLE'],
                 8.608850456110325),
                (3.5, ['inside-top', 'inside-middle', 'start-middle'], ['CIRCLE', 'ELLIPSE', 'LINE'],
                 8.623618776359327)):
            with self.subTest(height=height):
                raw, face = ellipse(18., 170., z=height), side(stock())
                forward, forward_corners = closest_tilted_ellipse_sector_corners(raw, face)
                self.assertEqual(forward_corners, CORNERS)
                self.assertEqual(list(forward.roles), roles)
                self.assertEqual([edge.geom_type.name for edge in forward.edges], types)
                self.assertAlmostEqual(sum(edge.length for edge in forward.edges), length, places=7)
                self.assert_locus(raw, face, forward, corner_slots=forward_corners)
                pose = cad.Pos(5., -7., 13.) * cad.Rot(-13., 23., 67.)
                reverse, moved_face = raw.reversed().moved(pose), face.moved(pose)
                backward, backward_corners = closest_tilted_ellipse_sector_corners(reverse, moved_face)
                self.assertEqual(list(backward.roles), roles[::-1])
                self.assertEqual(backward_corners, ((0, 'start-bottom'), (3, 'end-top')))
                self.assert_locus(reverse, moved_face, backward, corner_slots=backward_corners)

    def test_only_one_boundary_class_and_azimuth_tie_remain_ineligible(self):
        tall = side(cad.Solid.make_cylinder(3., 20., plane=cad.Plane(origin=(0., 0., -9.)), angle=120.)
                    .rotate(cad.Axis.Z, 300.))
        for raw, face, message in ((ellipse(38., 125.), side(stock()), 'both angular and axial'),
                                   (ellipse(18., 170., z=2.), tall, 'both angular and axial'),
                                   (ellipse(18., 300., z=3.5), side(stock()), 'ambiguous')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                closest_tilted_ellipse_sector_corners(raw, face)

    def test_saved_corner_roles_do_not_silently_disappear_on_source_reorientation(self):
        graph, support, sketch, receiver, key, index = fixture()
        source, target = graph.results[sketch.id], graph.results[support.id]
        link, geometry = make_surface_projection(sketch.id, source, key, support.id, target, index,
                                                 graph.body_names[support.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST)
        self.assertEqual(link['section_corner_roles'], [list(role) for role in CORNERS])
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE', 'ELLIPSE', 'LINE']}])
        with self.assertRaisesRegex(ValueError, 'corner plateaus'):
            validate_surface_projection({**link, 'section_corner_roles': [[0, 'end-top'], [0, 'start-bottom']]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse across cylinder corners.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_SECTOR_CORNERS_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        baseline = dict(opened.parameters)
        opened.set_parameters({**baseline, 'start': 38.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        opened.set_parameters(baseline)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges),
                         tuple(name for name, _ in geometry.edges))

    def test_real_panel_applies_one_exact_connected_path_without_extra_corner_edges(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, support, sketch, receiver, key, index = fixture()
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
        self.assertEqual(row.pieces, 3)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        changed = manager.history_edit_graph
        link, = changed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST)
        self.assertEqual(link['section_corner_roles'], [list(role) for role in CORNERS])
        self.assertEqual(len(changed.results[receiver.id].linked_edges), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
