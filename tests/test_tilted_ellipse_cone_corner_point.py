"""A constant finite nearest footprint is one linked 3D point, not a short edge."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_tilted_ellipse_cone_sector as sector_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cone_closest import conical_face, source_arc
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_projection_pair_review import SketchProjectionPairReview
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_projection_batch import review_projection_pairs
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_CONE_CORNER_POINT_ARCHIVE, TILTED_CONE_CORNER_POINT_MODES, closest_tilted_ellipse_cone_corner_point,
    tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    return sector_fixture.design(altitude=28., begin=310., end=335.)


def selection(graph, stock, source, key, index):
    return source.id, graph.results[source.id], key, stock.id, graph.results[stock.id], index, graph.body_names[stock.id]


class TiltedConeCornerPointTest(TestCase):
    def assert_one_world_point(self, points, expected):
        self.assertEqual(len(points), 1)
        self.assertLess((points[0]-expected).length, 2.e-7)

    def test_exact_four_finite_corner_points_and_independent_world_nearest_oracle(self):
        for start_side, interval in ((True, (102., 141.)), (False, (308., 336.))):
            for bottom, height in ((True, -12.), (False, 28.)):
                for radii in ((6., 9.), (9., 6.)):
                    with self.subTest(start=start_side, bottom=bottom, radii=radii):
                        pose = cad.Pos(7., -18., 11.) * cad.Rot(-13., 41., 12.)
                        face = conical_face(*radii, angle=100.).moved(pose)
                        raw = source_arc(*interval, z=height).reversed().moved(pose)
                        mode = tilted_ellipse_cone_mode(raw, face)
                        self.assertIn(mode, TILTED_CONE_CORNER_POINT_MODES)
                        result = closest_tilted_ellipse_cone_corner_point(raw, face, mode=mode)
                        chart = BRepAdaptor_Surface(face.wrapped, True)
                        u = chart.FirstUParameter() if start_side else chart.LastUParameter()
                        v = chart.FirstVParameter() if bottom else chart.LastVParameter()
                        self.assertLess((result-cad.Vector(chart.Value(u, v).Coord())).length, 2.e-7)
                        for i in range(41):
                            p = at_fraction(raw, i/40)
                            self.assertAlmostEqual(face.distance_to(cad.Vertex(*p)), (p-result).length, places=7)

    def test_corner_mode_refuses_generator_range_and_angular_gap_instead_of_fake_point(self):
        face = conical_face(angle=100.)
        mode = tilted_ellipse_cone_mode(source_arc(310., 335., z=28.), face)
        cases = ((source_arc(310., 335., z=8.), 'original corner'),
                 (source_arc(310., 335., z=-12.), 'original corner'),
                 (source_arc(100., 280., z=28.), 'ambiguous between'),
                 (source_arc(340., 75., z=28.), 'original conical side'))
        for source, problem in cases:
            with self.subTest(problem=problem), self.assertRaisesRegex(ValueError, problem):
                closest_tilted_ellipse_cone_corner_point(source, face, mode=mode)

    def test_point_archive_refuses_other_corner_and_can_detach_exact_model_point(self):
        graph, stock, source, receiver, key, index = design()
        link, geometry = make_surface_projection(*selection(graph, stock, source, key, index), closest=True)
        self.assertFalse(geometry.edges)
        self.assertTrue(geometry.spatial)
        point, = geometry.points
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact corner projected point.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_CONE_CORNER_POINT_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        self.assert_one_world_point(opened.results[receiver.id].linked_points, point)
        self.assertFalse(opened.results[receiver.id].linked_edges)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'altitude': -12.})
        row, = lost_projections(opened, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertTrue(row.can_relink)
        self.assertTrue(row.can_break)
        self.assert_one_world_point(opened.results[receiver.id].linked_points, point)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original corner'):
            make_surface_projection(*selection(opened, stock, source, key, index), closest=True,
                                    preserve_tilted_cone=link['direction_mode'])
        detached = detach_sketch_links(opened, receiver.id, (link['id'],))
        result = detached.results[receiver.id]
        self.assertFalse(result.linked_points)
        self.assert_one_world_point(result.detached_points, point)
        self.assertFalse(detached.feature_step(receiver.id).parameters.get('links'))
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assert_one_world_point(opened.results[receiver.id].linked_points, point)

    def test_batch_marks_point_only_result_usable_and_retains_excluded_state(self):
        graph, stock, source, _, key, index = design()
        target = stock.id, index
        build = lambda *_: make_surface_projection(*selection(graph, stock, source, key, index), closest=True)
        pairs, (finding,) = review_projection_pairs((key,), (target,), build, lambda address: address, limit=2)
        self.assertEqual(len(pairs), 1)
        self.assertEqual((finding.edge_count, finding.point_count), (0, 1))
        self.assertTrue(finding.usable)
        pairs, (excluded,) = review_projection_pairs((key,), (target,), build, lambda address: address, limit=2,
                                                     excluded={(key, *target)})
        self.assertFalse(pairs)
        self.assertFalse(excluded.included)
        self.assertFalse(excluded.usable)

    def test_visible_pair_review_reports_world_point_without_inventing_a_projected_edge(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, _, key, index = design()
        target = stock.id, index
        build = lambda *_: make_surface_projection(*selection(graph, stock, source, key, index), closest=True)
        _, findings = review_projection_pairs((key,), (target,), build, lambda address: address, limit=2)
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        language = ShellLanguage(SimpleNamespace(window=window))
        language.locale = 'Russian'
        panel = SketchProjectionPairReview({stock.id: 'Сектор конуса'}, language.text)
        self.addCleanup(panel.deleteLater)
        panel.set_show_all(True)
        panel.set_findings(findings)
        self.assertEqual(panel.pairs.topLevelItemCount(), 1)
        row = panel.pairs.topLevelItem(0)
        self.assertEqual(row.text(1), 'Проекция: рёбер 0, точек 1')
        self.assertEqual(row.checkState(2), QtCore.Qt.Checked)

    def test_native_russian_point_preview_applies_linked_and_independent_points_with_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        for keep_link in (True, False):
            with self.subTest(keep_link=keep_link):
                graph, stock, source, receiver, key, index = design()
                manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
                owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
                self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
                owner.shell_language = ShellLanguage(owner)
                owner.shell_language.locale = 'Russian'
                owner.choose_sketch_link_source = lambda kind, title, allowed: source.id if kind == 'sketch_curve' else stock.id
                initial = manager.history_edit_graph.to_data()
                self.assertTrue(owner.start_sketch_surface_projection())
                panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
                self.addCleanup(manager.stop_sketch_modifier)
                selector = panel.findChild(QtWidgets.QComboBox)
                selector.setCurrentIndex(selector.findData('closest'))
                session.set_projection_link(keep_link)
                self.assertEqual(session.keep_projection_link, keep_link)
                status = []
                manager.status_callback = status.append
                session.set_closest_guides(True)
                session._picked_source = lambda: key
                session._picked_target = lambda: index
                manager._on_click()
                manager._on_click()
                preview, = session.preview_geometry
                point, = preview.points
                self.assertFalse(preview.edges)
                self.assertEqual(len(session.preview), 3)
                label = 'Точные угловые точки конуса' if keep_link else 'Независимая проекция'
                self.assertTrue(any(label in text for text in status), status)
                self.assertEqual(manager.history_edit_graph.to_data(), initial)
                for button in (panel.apply_button, panel.done_button):
                    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
                result = manager.history_edit_graph.results[receiver.id]
                self.assertFalse(result.linked_edges)
                self.assert_one_world_point(result.linked_points if keep_link else result.detached_points, point)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), initial)
                self.assertFalse(manager.undo_solid())
