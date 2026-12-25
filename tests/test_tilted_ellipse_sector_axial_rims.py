"""Finite sector closest path crosses axial rims while its azimuth stays inside."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cylinder_sector import ellipse, fixture, side
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_ARCHIVE, TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST,
    closest_tilted_ellipse_sector_axial_rims,
)
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('inside-top', 'inside-middle', 'inside-bottom')
TYPES = ('CIRCLE', 'ELLIPSE', 'CIRCLE')


def stock():
    return cad.Solid.make_cylinder(3., 5., cad.Plane.XY, angle=120.).rotate(cad.Axis.Z, 300.)


def model():
    graph, support, sketch, receiver, key, _ = fixture()
    graph.edit(support.id, parameters={'brep': encode_body(stock())})
    index = next(i for i, face in enumerate(graph.results[support.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, support, sketch, receiver, key, index


class TiltedEllipseSectorAxialRimTest(TestCase):
    def assert_locus(self, raw, face, path, *, pose=cad.Location()):
        self.assertTrue(cad.Wire(path.edges).is_valid)
        for part in path.pieces:
            low, high = part.domain
            for t in (0., .18, .42, .61, .83, 1.):
                p = at_fraction(raw, low + (high - low) * t)
                q = at_fraction(part.edge, t)
                witness = cad.Vertex(*p).moved(pose.inverse()).center()
                expected = cad.Vector(.6 * witness.X, .6 * witness.Y, min(5., max(0., witness.Z)))
                self.assertLess((q - cad.Vertex(*expected).moved(pose).center()).length, 1.e-7)
                self.assertAlmostEqual(face.distance_to(cad.Vertex(*p)), (q - p).length, places=7)

    def test_exact_rim_events_and_directed_shapes_under_rigid_reverse(self):
        raw, face = ellipse(), side(stock())
        forward = closest_tilted_ellipse_sector_axial_rims(raw, face)
        self.assertEqual(forward.roles, ROLES)
        self.assertEqual(tuple(edge.geom_type.name for edge in forward.edges), TYPES)
        for part, angle, length in zip(forward.pieces, (39.82850417063033, 120.79558351835635, 125.),
                                       (.09574025449184231, 6.565091509954705, .22014273218939273), strict=True):
            self.assertAlmostEqual(part.domain[1], (angle - 38.) / (125. - 38.), places=9)
            self.assertAlmostEqual(part.edge.length, length, places=8)
        self.assert_locus(raw, face, forward)
        pose = cad.Pos(5., -7., 13.) * cad.Rot(-13., 23., 67.)
        reverse, moved_face = raw.reversed().moved(pose), face.moved(pose)
        backward = closest_tilted_ellipse_sector_axial_rims(reverse, moved_face)
        self.assertEqual(backward.roles, ROLES[::-1])
        self.assert_locus(reverse, moved_face, backward, pose=pose)

    def test_refuses_simultaneous_angular_clamp_and_native_azimuth_gap(self):
        face = side(stock())
        for arc in (ellipse(18., 125.), ellipse(110., 410.)):
            with self.assertRaisesRegex(ValueError, 'angular cylinder sector'):
                closest_tilted_ellipse_sector_axial_rims(arc, face)

    def test_archive_preserves_sector_axial_roles_until_original_source_is_restored(self):
        graph, support, sketch, receiver, key, index = model()
        source, target = graph.results[sketch.id], graph.results[support.id]
        link, geometry = make_surface_projection(sketch.id, source, key, support.id, target, index,
                                                 graph.body_names[support.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': list(TYPES)}])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse on sector axial rims.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        baseline = dict(opened.parameters)
        opened.set_parameters({**baseline, 'start': 18.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        new_source, new_target = opened.results[sketch.id], opened.results[support.id]
        with self.assertRaisesRegex(ValueError, 'angular cylinder sector'):
            make_surface_projection(sketch.id, new_source, key, support.id, new_target, index,
                                    opened.body_names[support.id], closest=True, preserve_tilted_sector_axial_rims=True)
        opened.set_parameters(baseline)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges),
                         tuple(name for name, _ in geometry.edges))

    def test_panel_previews_three_radial_rim_pieces_and_applies_one_undo(self):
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
        self.assertEqual(row.pieces, 3)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        current = manager.history_edit_graph
        link, = current.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
