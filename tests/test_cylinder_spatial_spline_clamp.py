"""One exact transition from a spatial cylinder rail to an axial rim."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_cylinder_spatial_spline as interior
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_intersection_review import _piece_labels
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_CLAMP, CYLINDER_SPATIAL_SPLINE_CLAMP_ARCHIVE,
    nearest_spatial_spline_on_cylinder, nearest_spatial_spline_with_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def layout():
    graph, stock, datum, source, receiver, key, index = interior.fixture()
    position = math.sqrt(17.)
    datum = replace(datum, parameters={**datum.parameters, 'origin': [0., 0., 2.],
                                       'normal': [0., -1./position, 4./position]})
    points = {'a': [8., 0.], 'b': [8., position], 'c': [6., 2.*position]}
    source = replace(source, parameters={**source.parameters, 'points': points})
    return graph.replacing_many({datum.id: datum, source.id: source}), stock, datum, source, receiver, key, index


class CylinderSpatialSplineClampTest(TestCase):
    def test_exact_bezier_and_rim_join_in_both_roles_orders_and_world_frames(self):
        poses = (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.))
        for pose in poses:
            for rise, start_z, rim, rim_role in ((2., 2., 3., 'cylinder-upper-rim'),
                                               (-2., 1., 0., 'cylinder-lower-rim')):
                for reverse in (False, True):
                    with self.subTest(pose=pose, rim=rim, reverse=reverse):
                        source = interior.source_curve(z_scale=rise).translate((0., 0., start_z-1.))
                        if reverse:
                            source = source.reversed()
                        source, face = source.moved(pose), interior.sector_face().moved(pose)
                        result = nearest_spatial_spline_with_rim(source, face)
                        order = ('cylinder-spatial-rail', rim_role)
                        self.assertEqual(result.roles, order[::-1] if reverse else order)
                        self.assertEqual([edge.geom_type for edge in result.edges],
                                         ([cad.GeomType.CIRCLE, cad.GeomType.BEZIER] if reverse else
                                          [cad.GeomType.BEZIER, cad.GeomType.CIRCLE]))
                        first, second = result.edges
                        junction = cad.Vertex(75./17., 40./17., rim).moved(pose).center()
                        self.assertLess((first.position_at(1.)-junction).length, 1.e-7)
                        self.assertLess((second.position_at(0.)-junction).length, 1.e-7)
                        axis = cad.Vertex(0., 0., 1.).moved(pose).center() - cad.Vertex(0., 0., 0.).moved(pose).center()
                        tangents = (first.tangent_at(1.).dot(axis), second.tangent_at(0.).dot(axis))
                        self.assertAlmostEqual(tangents[0 if reverse else 1], 0., places=9)
                        self.assertGreater(abs(tangents[1 if reverse else 0]), .1)
                        for i in range(21):
                            u = i/20.
                            t = (1.-u if reverse else u)/2.
                            point = cad.Vertex(5.*(1.-t*t)/(1.+t*t), 10.*t/(1.+t*t),
                                               min(3., max(0., start_z+2.*rise*t))).moved(pose)
                            raw = cad.Vertex(8.*(1.-t*t), 16.*t, start_z+2.*rise*t).moved(pose)
                            self.assertLess(min(edge.distance_to(point) for edge in result.edges), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (raw.center()-point.center()).length, places=7)

    def test_two_rims_endpoint_tolerance_and_missing_radial_square_fail_closed(self):
        target = interior.sector_face()
        for edge, issue in (
                (interior.source_curve(), 'exactly one'),
                (interior.source_curve(z_scale=5.).translate((0., 0., -2.)), 'exactly one'),
                (interior.source_curve(z_scale=2.), 'too close'),
                (interior.source_curve(.08, 2.).translate((0., 0., 1.)), 'radial distance')):
            with self.subTest(issue=issue), self.assertRaisesRegex(ValueError, issue):
                nearest_spatial_spline_with_rim(edge, target)
        with self.assertRaisesRegex(ValueError, 'strictly inside'):
            nearest_spatial_spline_on_cylinder(interior.source_curve(z_scale=2.).translate((0., 0., 1.)), target)

    def test_live_archive_pins_order_and_rim_but_allows_crossing_station_to_move(self):
        graph, stock, datum, source, receiver, key, index = layout()
        draft, exact = interior.project(graph, stock, source, key, index)
        names = tuple(name for name, _ in exact.edges)
        self.assertEqual(draft['direction_mode'], CYLINDER_SPATIAL_SPLINE_CLAMP)
        self.assertEqual(draft['section_roles'], ['cylinder-spatial-rail', 'cylinder-upper-rim'])
        with self.assertRaisesRegex(ValueError, 'owned axial rim arc'):
            validate_surface_projection({**draft, 'section_roles': draft['section_roles'][::-1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [draft]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact mixed cylindrical rail.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_CLAMP_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            old = Path(work, 'Unsupported mixed archive.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        self.assertEqual(opened.results[receiver.id].reference_section_curves, set(names))
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 2.2]})
        after = opened.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in after.linked_edges), names)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertGreater(after.linked_edges[1][1].length, exact.edges[1][1].length)
        candidate, _ = interior.project(opened, stock, source, key, index, preserve_cylinder_spatial_clamp=True)
        self.assertEqual(candidate['section_roles'], draft['section_roles'])
        normal = list(datum.parameters['normal'])
        normal[1] *= -1.
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 1.], 'normal': normal})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, draft['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        fresh, _ = interior.project(opened, stock, source, key, index)
        self.assertEqual(fresh['section_roles'], ['cylinder-spatial-rail', 'cylinder-lower-rim'])
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., .5]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'exactly one'):
            interior.project(opened, stock, source, key, index, preserve_cylinder_spatial_clamp=True)

    def test_native_russian_preview_keeps_individual_review_pieces_and_one_undo(self):
        self._native_piece_review(
            layout(), CYLINDER_SPATIAL_SPLINE_CLAMP, ('BEZIER', 'CIRCLE'),
            ('cylinder-spatial-rail', 'cylinder-upper-rim'),
            ('Пространственный сплайн на цилиндре', 'Верхняя кромка цилиндра'),
        )

    def _native_piece_review(self, case, mode, native_types, roles, labels, *, corner=None, corners=(), expected_status=None):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, _, source, receiver, key, index = case
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        messages = []
        manager.status_callback = messages.append
        original = manager.history_edit_graph.to_data()
        owner.choose_sketch_link_source = lambda kind, title, allowed: source.id if kind == 'sketch_curve' else stock.id
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        (pending,) = session.preview_links
        self.assertEqual(pending['direction_mode'], mode)
        (branch,) = session.review_rows
        self.assertEqual(branch.pieces, len(roles))
        self.assertEqual(tuple(piece.native_type for piece in branch.details), native_types)
        self.assertEqual(tuple(piece.role for piece in branch.details), roles)
        self.assertEqual(len(session.section_piece_actors), len(roles))
        if corner is not None:
            corners = (corner,)
        if corners:
            from UI.main.sketch_intersection_review import SketchIntersectionReview

            self.assertEqual(branch.cylinder_corners, tuple(item[:2] for item in corners))
            review = panel.findChild(SketchIntersectionReview)
            row = review.rows.topLevelItem(0)
            for _, _, caption in corners:
                self.assertIn(caption, row.text(0))
                self.assertIn(caption, row.toolTip(0))
            self.assertEqual(row.childCount(), len(roles))
        captions = [_piece_labels(owner.shell_language.text, i, piece, {})[0]
                    for i, piece in enumerate(branch.details, 1)]
        for label, caption in zip(labels, captions, strict=True):
            self.assertIn(label, caption)
        prompt = expected_status or f'Предпросмотр ближайшего пути: 1 кривых, {len(roles)} рёбер'
        self.assertTrue(any(prompt in msg for msg in messages), messages)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        linked = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(tuple(edge.geom_type.name for _, edge in linked), native_types)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
