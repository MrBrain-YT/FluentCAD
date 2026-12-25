"""One exact open closest path touches both angular sides of a cylinder sector."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_sector_side as single_side
from test_tilted_ellipse_cylinder_sector import ellipse, fixture, side, stock
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_SECTOR_BOTH_SIDES_ARCHIVE, TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST,
    TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST, closest_tilted_ellipse_sector_both_sides,
)
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('end-middle', 'inside-middle', 'start-middle')
TYPES = ('LINE', 'ELLIPSE', 'LINE')


def model():
    graph, support, sketch, receiver, key, index = fixture()
    graph.set_parameters({**graph.parameters, 'start': 18., 'end': 170.})
    return graph, support, sketch, receiver, key, index


class TiltedEllipseSectorBothSidesTest(TestCase):
    assert_locus = single_side.TiltedEllipseSectorSideTest.assert_locus

    def test_exact_three_piece_azimuth_clamps_retain_directed_events_and_rigid_reverse(self):
        raw, face = ellipse(18., 170.), side(stock())
        path = closest_tilted_ellipse_sector_both_sides(raw, face)
        self.assertEqual(path.roles, ROLES)
        self.assertEqual(tuple(edge.geom_type.name for edge in path.edges), TYPES)
        for actual, expected in zip(path.edges, (.3321679300524849, 9.274684935396479, .46401471067178734),
                                    strict=True):
            self.assertAlmostEqual(actual.length, expected, places=8)
        self.assertAlmostEqual(path.pieces[0].domain[1], (30. - 18.) / (170. - 18.), places=9)
        self.assertAlmostEqual(path.pieces[1].domain[1], (150. - 18.) / (170. - 18.), places=9)
        self.assert_locus(raw, face, path)
        pose = cad.Pos(5., -7., 13.) * cad.Rot(-13., 23., 67.)
        reverse, moved_face = raw.reversed().moved(pose), face.moved(pose)
        moved = closest_tilted_ellipse_sector_both_sides(reverse, moved_face)
        self.assertEqual(moved.roles, ROLES[::-1])
        self.assert_locus(reverse, moved_face, moved)
        for first, last in zip(moved.edges, reversed(path.edges), strict=True):
            self.assertLess((first.position_at(0.) - cad.Vertex(*last.position_at(1.)).moved(pose).center()).length, 1.e-7)

    def test_rejects_one_side_ambiguous_gap_or_retraced_generator(self):
        for raw, message in ((ellipse(18., 100.), 'both opposite'),
                             (ellipse(18., 300.), 'ambiguous'),
                             (ellipse(-5., 170.), 'reverses height'),
                             (ellipse(18., 170., z=6.9), 'axial cylinder band')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                closest_tilted_ellipse_sector_both_sides(raw, side(stock()))

    def test_distinct_archive_and_stale_restore_when_only_one_boundary_remains(self):
        graph, support, sketch, receiver, key, index = model()
        source, target = graph.results[sketch.id], graph.results[support.id]
        link, geometry = make_surface_projection(sketch.id, source, key, support.id, target, index,
                                                 graph.body_names[support.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': list(TYPES)}])
        with self.assertRaisesRegex(ValueError, 'side topology'):
            validate_surface_projection({**link, 'section_roles': ['end-middle', 'inside-middle', 'end-middle']})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse across both sector sides.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_SECTOR_BOTH_SIDES_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        baseline = dict(opened.parameters)
        opened.set_parameters({**baseline, 'start': 38.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        current_source, current_target = opened.results[sketch.id], opened.results[support.id]
        current, _ = make_surface_projection(sketch.id, current_source, key, support.id, current_target, index,
                                            opened.body_names[support.id], closest=True)
        self.assertEqual(current['direction_mode'], TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'both opposite'):
            make_surface_projection(sketch.id, current_source, key, support.id, current_target, index,
                                    opened.body_names[support.id], closest=True, preserve_tilted_both_sector_sides=True)
        opened.set_parameters(baseline)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges),
                         tuple(name for name, _ in geometry.edges))

    def test_panel_reviews_and_applies_one_three_piece_path(self):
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
        result = manager.history_edit_graph
        link, = result.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST)
        self.assertEqual(link['section_roles'], list(ROLES))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
