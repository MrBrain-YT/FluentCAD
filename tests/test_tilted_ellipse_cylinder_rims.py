"""Finite cylindrical side/rim Closest Point on one coaxial oblique ellipse arc."""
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
from test_tilted_ellipse_cylinder_closest import design, ellipse, cylinder
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
    validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_RIMS_ARCHIVE, TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST,
    closest_tilted_ellipse_cylinder_rims,
)
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('inside-top', 'inside-middle', 'inside-bottom', 'inside-middle')
TYPES = ('CIRCLE', 'ELLIPSE', 'CIRCLE', 'ELLIPSE')


def band():
    solid = cad.Solid.make_cylinder(3., 5., cad.Plane.XY)
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)


def model():
    graph, stock, sketch, receiver, key, index = design()
    graph.set_parameters({**graph.parameters, 'height': 5.})
    graph.edit(stock.id, parameters={**stock.parameters, 'dimensions': ['body_radius', 'height'],
                                     'position': [0., 0., 2.5]})
    frame = graph.feature_step(sketch.input_id)
    graph.edit(frame.id, parameters={**frame.parameters, 'origin': [0., 0., 2.]})
    return graph, stock, sketch, receiver, key, index


class TiltedEllipseCylinderRimsTest(TestCase):
    def assert_locus(self, raw, face, path, *, pose=cad.Location()):
        normal = pose.inverse()
        for piece in path.pieces:
            low, high = piece.domain
            for t in (0., .14, .39, .63, .89, 1.):
                source = at_fraction(raw, low + (high - low) * t)
                p = cad.Vertex(*source).moved(normal).center()
                expected = cad.Vector(p.X * .6, p.Y * .6, min(5., max(0., p.Z)))
                output = at_fraction(piece.edge, t)
                q = cad.Vertex(*output).moved(normal).center()
                self.assertLess((q - expected).length, 1.e-7)
                self.assertAlmostEqual(face.distance_to(cad.Vertex(*source)), (source - output).length, places=7)
        self.assertAlmostEqual(path.pieces[0].domain[0], 0.)
        self.assertAlmostEqual(path.pieces[-1].domain[1], 1.)
        self.assertAlmostEqual(sum(edge.length for edge in path.edges), 18.849770819718913, places=7)
        self.assertTrue(cad.Wire(path.edges).is_valid)

    def test_exact_axis_clamps_yield_one_connected_path_and_preserve_reverse_under_motion(self):
        raw = ellipse(z=2.)
        face = band()
        normal = closest_tilted_ellipse_cylinder_rims(raw, face)
        self.assertEqual(normal.roles, ROLES)
        self.assertEqual(tuple(edge.geom_type.name for edge in normal.edges), TYPES)
        self.assert_locus(raw, face, normal)
        pose = cad.Pos(9., 7., -4.) * cad.Rot(23., -19., 54.)
        reversed_source, moved_face = raw.reversed().moved(pose), face.moved(pose)
        swapped = closest_tilted_ellipse_cylinder_rims(reversed_source, moved_face)
        self.assertEqual(swapped.roles, ROLES[::-1])
        self.assertEqual(tuple(edge.geom_type.name for edge in swapped.edges), TYPES[::-1])
        self.assert_locus(reversed_source, moved_face, swapped, pose=pose)

    def test_sector_closed_all_rim_and_interior_only_are_not_promoted(self):
        for source, face, reason in ((ellipse(z=2., full=True), band(), 'open elliptical arc'),
                                    (ellipse(z=2.), cylinder(angle=180.), 'complete cylindrical band'),
                                    (ellipse(z=13.), band(), 'side and axial rim intervals'),
                                    (ellipse(z=1.), cylinder(), 'side and axial rim intervals')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                closest_tilted_ellipse_cylinder_rims(source, face)

    def test_graph_archive_pins_native_pieces_stales_when_rim_roles_change_then_recovers(self):
        graph, stock, sketch, receiver, key, index = model()
        target, original = graph.results[stock.id], graph.results[sketch.id]
        link, geometry = make_surface_projection(sketch.id, original, key, stock.id, target, index,
                                                 graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': list(TYPES)}])
        self.assertEqual(tuple(edge.geom_type.name for _, edge in geometry.edges), TYPES)
        with self.assertRaisesRegex(ValueError, 'side and rim topology'):
            validate_surface_projection({**link, 'section_roles': list(reversed(ROLES))})
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_surface_projection(sketch.id, original, key, stock.id, target, index,
                                    graph.body_names[stock.id], closest=True, preserve_tilted_ellipse=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse with rim clamps.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_CYLINDER_RIMS_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'body_radius': 3.6})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges),
                         tuple(name for name, _ in geometry.edges))
        opened.set_parameters({**params, 'height': 20.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        changed_stock = opened.results[stock.id]
        ordinary, _ = make_surface_projection(sketch.id, opened.results[sketch.id], key, stock.id,
                                             changed_stock, index, opened.body_names[stock.id], closest=True)
        self.assertEqual(ordinary['direction_mode'], TILTED_ELLIPSE_CYLINDER_CLOSEST)
        with self.assertRaises(ValueError):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, stock.id, changed_stock,
                                    index, opened.body_names[stock.id], closest=True,
                                    preserve_tilted_ellipse_rims=True)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_panel_review_applies_four_exact_pieces_in_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = model()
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
        row, = session.review_rows
        self.assertEqual(row.pieces, 4)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph
        link, = result.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertEqual(tuple(shape.geom_type.name for _, shape in result.results[receiver.id].linked_edges), TYPES)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
