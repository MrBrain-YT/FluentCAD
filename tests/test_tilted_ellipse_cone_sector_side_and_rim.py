"""Simultaneous finite side/rim use when both trigger without a constant corner."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_redefine_tilted_closest_paths as redefine_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_sector as sector_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cone_closest import conical_face, source_arc
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_SECTOR_CLIPPED, TILTED_ELLIPSE_CONE_SECTOR_CLIPPED_ARCHIVE, TILTED_ELLIPSE_CONE_SECTOR_CORNERS,
    closest_tilted_ellipse_on_cone_sector_corners, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    return sector_fixture.design(altitude=14.8, begin=340., end=470.)


class ConeSectorSideRimTest(TestCase):
    def test_partial_rim_arc_can_appear_between_two_quartics_without_a_corner(self):
        for z, end, roles in (
                (14.8, 110., ('end-middle', 'inside-middle', 'inside-top', 'inside-middle', 'start-middle')),
                (-.3, 85., ('end-middle', 'inside-middle', 'inside-bottom'))):
            for reverse in (False, True):
                with self.subTest(z=z, reverse=reverse):
                    raw = source_arc(340., end, z=z)
                    face = conical_face(angle=100.)
                    if reverse:
                        pose = cad.Pos(14., -21., 8.) * cad.Rot(23., 14., -25.)
                        face, raw = face.moved(pose), raw.reversed().moved(pose)
                    self.assertEqual(tilted_ellipse_cone_mode(raw, face), TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
                    path, corners = closest_tilted_ellipse_on_cone_sector_corners(
                        raw, face, mode=TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
                    self.assertFalse(corners)
                    self.assertEqual(path.roles, roles[::-1] if reverse else roles)
                    self.assertAlmostEqual(path.pieces[0].domain[0], 0.)
                    self.assertAlmostEqual(path.pieces[-1].domain[1], 1.)
                    wire = cad.Wire(path.edges)
                    self.assertTrue(wire.is_valid)
                    self.assertFalse(wire.is_closed)
                    for i in range(73):
                        p = cad.Vertex(*at_fraction(raw, i/72))
                        self.assertAlmostEqual(face.distance_to(p), wire.distance_to(p), places=7)

    def test_archive_preserves_no_corner_recipe_when_the_same_face_acquires_a_constant_plateau(self):
        graph, stock, sketch, receiver, key, index = design()
        link, geometry = make_surface_projection(sketch.id, graph.results[sketch.id], key, stock.id,
                                                 graph.results[stock.id], index, graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
        self.assertNotIn('section_corner_roles', link)
        self.assertEqual(link['section_topology'][0]['types'], ['LINE', 'BSPLINE', 'CIRCLE', 'BSPLINE', 'LINE'])
        with self.assertRaisesRegex(ValueError, 'generator, side and rim'):
            validate_surface_projection({**link, 'section_roles': ['inside-middle']*5})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Cone sector with separated trim events.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],
                                 TILTED_ELLIPSE_CONE_SECTOR_CLIPPED_ARCHIVE)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'altitude': 15.4})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        expected_names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], expected_names)
        args = sketch.id, opened.results[sketch.id], key, stock.id, opened.results[stock.id], index, opened.body_names[stock.id]
        replacement, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(replacement['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_CORNERS)
        with self.assertRaisesRegex(ValueError, 'without a corner plateau'):
            make_surface_projection(*args, closest=True, preserve_tilted_cone=TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], expected_names)

    def test_all_five_pieces_stay_world_fixed_when_redefining_the_receiving_plane(self):
        graph, _, _, receiver, station, raised, _, _, exact = redefine_fixture.design(design)
        before = graph.results[receiver.id]
        for target in (station, raised):
            plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
            after = plan.graph.results[receiver.id]
            self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in exact.edges))
            self.assertEqual(after.profile_keys, before.profile_keys)
            self.assertEqual(after.reference_section_curves, before.reference_section_curves)
            self.assertEqual(len(after.linked_edges), 5)
            self.assertTrue(all((before_edge.position_at(.37)-after_edge.position_at(.37)).length < 1.e-7
                                for (_, before_edge), (_, after_edge) in zip(before.linked_edges, after.linked_edges)))

    def test_native_five_piece_preview_keeps_order_and_is_one_undo(self):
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
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
        self.assertNotIn('section_corner_roles', pending)
        self.assertEqual(pending['section_topology'][0]['types'], ['LINE', 'BSPLINE', 'CIRCLE', 'BSPLINE', 'LINE'])
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        for button in (panel.apply_button, panel.done_button):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
