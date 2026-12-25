"""One exact finite conical generator for an entire angularly clamped arc."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_sector as sector_fixture
import test_tilted_ellipse_cone_sector_sides as side_fixture
from test_tilted_ellipse_cone_closest import conical_face, source_arc
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_piecewise_cylinder_closest import RoundClosestPath, RoundClosestPiece
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_START_SIDE, TILTED_ELLIPSE_CONE_END_SIDE, TILTED_ELLIPSE_CONE_SINGLE_SIDE_ARCHIVE,
    closest_tilted_ellipse_on_cone_single_side, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    graph, stock, sketch, receiver, key, index = sector_fixture.design()
    graph.set_parameters({**graph.parameters, 'arc_begin': 310., 'arc_end': 335.})
    return graph, stock, sketch, receiver, key, index


class TiltedConeSingleSideTest(TestCase):
    assert_true_closest = side_fixture.TiltedConeSectorSidesTest.assert_true_closest

    def test_pinned_generator_uses_true_meridian_station_and_keeps_source_direction(self):
        for begin, end, mode, role in ((105., 128., TILTED_ELLIPSE_CONE_START_SIDE, 'start-middle'),
                                       (310., 335., TILTED_ELLIPSE_CONE_END_SIDE, 'end-middle')):
            for radii in ((6., 9.), (9., 6.)):
                for reverse in (False, True):
                    with self.subTest(mode=mode, reversed=reverse, radii=radii):
                        source = source_arc(begin, end)
                        face = conical_face(*radii, angle=100.)
                        if reverse:
                            pose = cad.Pos(-8., 14., 21.) * cad.Rot(-24., 37., -12.)
                            source, face = source.reversed().moved(pose), face.moved(pose)
                        self.assertEqual(tilted_ellipse_cone_mode(source, face), mode)
                        result = closest_tilted_ellipse_on_cone_single_side(source, face, mode=mode)
                        self.assertEqual(result.geom_type, cad.GeomType.LINE)
                        self.assertGreater(result.length, 1.e-5)
                        self.assert_true_closest(source, face, RoundClosestPath((RoundClosestPiece(role, (0., 1.), result),)))

    def test_invalid_scope_neither_changes_side_nor_implicitly_returns_mixed_path(self):
        face = conical_face(angle=100.)
        mode = TILTED_ELLIPSE_CONE_END_SIDE
        for source, problem in (
                (source_arc(105., 130.), 'original conical side'),
                (source_arc(335., 40.), 'original conical side'),
                (source_arc(100., 280.), 'ambiguous between'),
                (source_arc(310., 335., z=-12.), 'also reaches a finite meridian rim')):
            with self.subTest(problem=problem), self.assertRaisesRegex(ValueError, problem):
                closest_tilted_ellipse_on_cone_single_side(source, face, mode=mode)

    def test_persisted_generator_cannot_jump_to_other_boundary_on_parameter_change(self):
        graph, stock, sketch, receiver, key, index = design()
        target, model = graph.results[stock.id], graph.results[sketch.id]
        link, geometry = make_surface_projection(sketch.id, model, key, stock.id, target, index,
                                                 graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_END_SIDE)
        name, before = geometry.edges[0]
        self.assertEqual(before.geom_type, cad.GeomType.LINE)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named single conical generator.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_SINGLE_SIDE_ARCHIVE)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'arc_begin': 106., 'arc_end': 130.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        old_name, kept = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(old_name, name)
        self.assertLess((before.position_at(.5)-kept.position_at(.5)).length, 1.e-7)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original conical side'):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, stock.id,
                                    opened.results[stock.id], index, opened.body_names[stock.id], closest=True,
                                    preserve_tilted_cone=TILTED_ELLIPSE_CONE_END_SIDE)
        opened.set_parameters({**params, 'arc_end': 342.})
        self.assertFalse(lost_projections(opened, receiver.id))
        same_name, changed = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(same_name, name)
        self.assertGreater(changed.length, before.length)

    def test_native_russian_generator_preview_shows_one_line_and_two_guides(self):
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
        session.set_closest_guides(True)
        status = []
        manager.status_callback = status.append
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        pending, = session.preview_links
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CONE_END_SIDE)
        self.assertTrue(any('Точная образующая конуса:' in line for line in status), status)
        self.assertEqual(len(session.preview), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        for button in (panel.apply_button, panel.done_button):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
