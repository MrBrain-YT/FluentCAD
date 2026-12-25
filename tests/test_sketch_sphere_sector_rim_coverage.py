"""Exact conic coverage on spherical latitude rims with angular bounds."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_conic_sphere_band import (
    SPHERE_SECTOR_LOWER_RIM_COVERAGE, SPHERE_SECTOR_RIM_COVERAGE_ARCHIVE, SPHERE_SECTOR_UPPER_RIM_COVERAGE,
    closest_conic_coverage_on_sphere_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_conic_sphere_sector import face_of, sphere_sector
from test_sketch_project_ellipse_cylinder import ellipse


WIDTH = 65.


def design():
    stock = _frozen(sphere_sector(WIDTH, -20., 25.))
    plane = Feature.create('High conic plane', 'datum_plane', {'origin': [0., 0., 30.]})
    source = Feature.create('Eccentric ellipse', 'planar_sketch', {
        'points': {'x': ['cx', 'cy']},
        'entities': [{'type': 'ellipse', 'center': 'x', 'radius_x': 8., 'radius_y': 3.}],
    }, plane.id)
    receiver = Feature.create('Closest projection', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, receiver], {'cx': 11., 'cy': 0.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE)
    return graph, stock, source, receiver, key, index


class SphericalSectorRimCoverageTest(TestCase):
    def assert_native_nearest(self, source, face, result):
        self.assertTrue(result.is_valid)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        for station in np.linspace(0., 1., 37):
            origin = cad.Vertex(*source.position_at(float(station)))
            self.assertAlmostEqual(result.distance_to(origin), face.distance_to(origin), places=6)
        for station in (0., .19, .42, .88, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(station))), 2.e-7)

    def test_upper_and_lower_rim_clamp_the_meridian_exactly_with_pose_and_direction(self):
        face = face_of(sphere_sector(WIDTH, -20., 25.))
        pairs = (
            (ellipse((11., 0., 30.)), 25., SPHERE_SECTOR_UPPER_RIM_COVERAGE, math.atan(3./math.sqrt(121.-64.))),
            (circle((11., 0., -30.)), -20., SPHERE_SECTOR_LOWER_RIM_COVERAGE, math.asin(3./11.)),
        )
        for source, latitude, expected_mode, angle in pairs:
            with self.subTest(mode=expected_mode):
                edge, mode = closest_conic_coverage_on_sphere_rim(source, face, sector=True)
                self.assertEqual(mode, expected_mode)
                self.assert_native_nearest(source, face, edge)
                latitude = math.radians(latitude)
                radius = 5. * math.cos(latitude)
                np.testing.assert_allclose(tuple(edge.position_at(0.)), (radius, 0., 5. * math.sin(latitude)), atol=1.e-7)
                self.assertAlmostEqual(edge.length, radius * angle, places=7)
                pose = cad.Pos(-7., 2., 9.) * cad.Rot(23., 19., -11.)
                mapped, _ = closest_conic_coverage_on_sphere_rim(source.reversed().moved(pose), face.moved(pose),
                                                                sector=True, preserve_mode=mode)
                self.assert_native_nearest(source.reversed().moved(pose), face.moved(pose), mapped)
                for t in (0., .2, .5, .81, 1.):
                    np.testing.assert_allclose(tuple(mapped.position_at(t)), tuple(edge.moved(pose).position_at(1.-t)),
                                               atol=1.e-7)

    def test_sector_guard_distinguishes_ambiguity_negative_depth_and_collapsed_point(self):
        target = face_of(sphere_sector(WIDTH, -20., 25.))
        middle_of_missing_longitude = math.pi + math.radians(WIDTH) * .5

        def source_at(angle):
            return circle((14. * math.cos(angle), 14. * math.sin(angle), 30.))

        for phase, error in ((middle_of_missing_longitude, 'ambiguous between'),
                             (math.radians(-112.), 'beyond the proven meridian clamp'),
                             (math.radians(-43.), 'projects to a point')):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                closest_conic_coverage_on_sphere_rim(source_at(phase), target, sector=True)
        with self.assertRaisesRegex(ValueError, 'requires an angularly trimmed face'):
            closest_conic_coverage_on_sphere_rim(source_at(0.), face_of(sphere_sector(360., -20., 25.)), sector=True)

    def test_native_link_does_not_choose_the_other_branch_and_recovers_exact_cached_arc(self):
        graph, target, source, receiver, key, index = design()
        link, result = make_surface_projection(source.id, graph.results[source.id], key, target.id, graph.latest_solid,
                                               index, graph.body_names[target.id], closest=True)
        self.assertEqual(link['direction_mode'], SPHERE_SECTOR_UPPER_RIM_COVERAGE)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Projected conic on spherical sector.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), SPHERE_SECTOR_RIM_COVERAGE_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
        reopened.set_parameters({'cx': 13., 'cy': 0.})
        (edge_id, shortened), = reopened.results[receiver.id].linked_edges
        self.assertFalse(reopened.link_issues)
        self.assertLess(shortened.length, result.edges[0][1].length)
        middle = math.pi + math.radians(WIDTH) * .5
        reopened.set_parameters({'cx': 11. * math.cos(middle), 'cy': 11. * math.sin(middle)})
        self.assertIn('ambiguous between', reopened.link_issues[receiver.id][link['id']])
        (saved_id, cached), = reopened.results[receiver.id].linked_edges
        self.assertEqual(saved_id, edge_id)
        self.assertAlmostEqual(cached.length, shortened.length, places=6)
        reopened.set_parameters({'cx': 11., 'cy': 0.})
        self.assertFalse(reopened.link_issues)
        self.assertAlmostEqual(reopened.results[receiver.id].linked_edges[0][1].length, result.edges[0][1].length,
                               places=6)

    def test_real_viewport_sector_guides_preview_and_one_undo(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, target, source, receiver, key, index = design()
        original = graph.to_data()
        scene = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.parametric_graph = graph
        manager.start_history_sketch(receiver.id)
        scene.view_isometric()
        scene.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, target.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        panel = SketchIntersectionReview(str, projected=True)
        self.addCleanup(panel.close)
        panel.attach(session)
        session.source, session.face, session.closest_guides = key, index, True
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'], SPHERE_SECTOR_UPPER_RIM_COVERAGE)
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(session.confirm())
        (_, actual), = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assert_native_nearest(session.lines[key], graph.latest_solid.faces()[index], actual)
        saved, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        session.close()
        review_link = SketchSurfaceProjectionSession(manager, source.id, target.id, lambda: ('closest', None),
                                                     repair_id=saved['id'])
        self.addCleanup(review_link.close)
        review_link.source, review_link.face = key, index
        review_link._preview_faces((index,))
        self.assertEqual(review_link.preview_link['direction_mode'], SPHERE_SECTOR_UPPER_RIM_COVERAGE)
        self.assertEqual(review_link.preview_link['id'], saved['id'])
        review_link.close()
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
