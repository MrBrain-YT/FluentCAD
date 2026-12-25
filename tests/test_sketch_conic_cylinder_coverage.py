"""Reversing transverse conics yield one exact arc on a full finite cylinder."""
from math import asin, atan, pi, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_ellipse_cylinder_closest import (
    CIRCULAR_CYLINDER_COVERAGE, CONIC_CYLINDER_COVERAGE_ARCHIVE, ELLIPTICAL_CYLINDER_COVERAGE,
    closest_conic_coverage_on_cylinder, closest_ellipse_on_cylinder,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession, available_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sketch_project_ellipse_cylinder import ellipse, side


def circle(center):
    return cad.Edge.make_circle(3., plane=cad.Plane(center))


def design(kind):
    is_circle = kind == 'circle'
    solid = Feature.create('Native cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [5., 8.]})
    plane = Feature.create('Transverse plane', 'datum_plane', {'origin': [0., 0., 3.]})
    entity = {'type': kind, 'center': 'x', **({'radius': 3.} if is_circle else {'radius_x': 8., 'radius_y': 3.})}
    source = Feature.create('Source conic', 'planar_sketch', {'points': {'x': ['eccentricity', 0.]},
                            'entities': [entity]}, plane.id)
    graph = FeatureGraph([solid, plane, source], {'eccentricity': 11.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    face_index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    link, result = make_surface_projection(source.id, graph.results[source.id], key, solid.id, graph.latest_solid,
                                           face_index, graph.body_names[solid.id], closest=True)
    destination = Feature.create('Linked closest coverage', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
    return graph.inserting(len(graph.features), [destination]), solid, source, key, face_index, destination, link, result


class ConicCylinderCoverageTest(TestCase):
    def assert_nearest(self, source, result, face):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        for station in np.linspace(0., 1., 49):
            witness = cad.Vertex(*source.position_at(float(station)))
            self.assertAlmostEqual(result.distance_to(witness), face.distance_to(witness), places=6)
        for station in (.0, .17, .38, .7, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(station))), 1.e-7)

    def test_exact_closed_offset_elliptic_and_round_coverage_with_axial_clamp(self):
        face = side()
        for source, is_circle, half_angle in (
                (ellipse((11., 0., 12.)), False, atan(3. / sqrt(11.**2 - 8.**2))),
                (circle((11., 0., -4.)), True, asin(3. / 11.))):
            with self.subTest(circle=is_circle):
                with self.assertRaisesRegex(ValueError, 'reaches the cylinder axis or reverses'):
                    closest_ellipse_on_cylinder(source, face, circle=is_circle)
                edge = closest_conic_coverage_on_cylinder(source, face, circle=is_circle)
                self.assertAlmostEqual(edge.length, 10. * half_angle, places=7)
                self.assertAlmostEqual(edge.position_at(.5).Z, 0. if is_circle else 8.)
                self.assert_nearest(source, edge, face)
                reversed_edge = closest_conic_coverage_on_cylinder(source.reversed(), face, circle=is_circle)
                for t in (0., .21, .48, .85, 1.):
                    np.testing.assert_allclose(tuple(edge.position_at(t)), tuple(reversed_edge.position_at(1.-t)),
                                               atol=2.e-7)

    def test_trimmed_ellipse_includes_only_the_actual_angle_extrema_and_survives_rigid_motion(self):
        source = ellipse((11., 0., 3.), 64., 198.)
        target = side()
        baseline = closest_conic_coverage_on_cylinder(source, target)
        self.assert_nearest(source, baseline, target)
        self.assertLess(baseline.length, 10. * atan(3. / sqrt(11.**2 - 8.**2)))
        pose = cad.Pos(-7., 2., 11.) * cad.Rot(31., -23., 11.)
        moved = closest_conic_coverage_on_cylinder(source.moved(pose), target.moved(pose))
        self.assert_nearest(source.moved(pose), moved, target.moved(pose))
        for t in (0., .35, .7, 1.):
            np.testing.assert_allclose(tuple(moved.position_at(t)), tuple(baseline.moved(pose).position_at(t)), atol=1.e-7)

    def test_axis_contact_tilt_and_sector_never_guess_one_arc(self):
        for source in (ellipse((8., 0., 3.)), ellipse((0., -3., 3.))):
            with self.subTest(source=tuple(source.center())), self.assertRaisesRegex(ValueError, 'touches the cylinder axis'):
                closest_conic_coverage_on_cylinder(source, side())
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            closest_conic_coverage_on_cylinder(ellipse((11., 0., 3.), z_dir=(0., .6, .8)), side())
        with self.assertRaisesRegex(ValueError, 'full cylindrical side'):
            closest_conic_coverage_on_cylinder(ellipse((11., 0., 3.)), side(angle=100.))

    def test_link_picker_archive_replays_exact_arc_then_retains_certified_cache_on_axis_contact(self):
        for kind, mode, touch in (('ellipse', ELLIPTICAL_CYLINDER_COVERAGE, 8.),
                                  ('circle', CIRCULAR_CYLINDER_COVERAGE, 3.)):
            with self.subTest(kind=kind):
                graph, solid, source, key, index, destination, link, geometry = design(kind)
                self.assertEqual(link['direction_mode'], mode)
                self.assertEqual(list(available_projection_curves(graph.results[source.id], mode)), [key])
                name, arc = geometry.edges[0]
                self.assert_nearest(dict(named_surface_projection_curves(graph.results[source.id]))[key],
                                    arc, graph.latest_solid.faces()[index])
                with TemporaryDirectory() as folder:
                    file = Path(folder, 'Conic coverage.fcad')
                    save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(file), CONIC_CYLINDER_COVERAGE_ARCHIVE)
                    reopened = load_snapshot(file, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), graph.to_data())
                reopened.set_parameters({'eccentricity': 13.})
                (stored_name, rebuilt), = reopened.results[destination.id].linked_edges
                self.assertEqual(stored_name, name)
                self.assertLess(rebuilt.length, arc.length)
                self.assertFalse(reopened.link_issues)
                reopened.set_parameters({'eccentricity': touch})
                self.assertIn(link['id'], reopened.link_issues[destination.id])
                (cached_name, cached), = reopened.results[destination.id].linked_edges
                self.assertEqual(cached_name, name)
                self.assertAlmostEqual(cached.length, rebuilt.length, places=6)
                reopened.set_parameters({'eccentricity': 11.})
                self.assertFalse(reopened.link_issues)
                self.assertAlmostEqual(reopened.results[destination.id].linked_edges[0][1].length, arc.length, places=6)

    def test_relink_session_keeps_exact_coverage_mode_and_one_circular_preview(self):
        graph, solid, source, key, index, destination, link, geometry = design('ellipse')
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = graph, destination.id
        manager.plotter = Mock()
        manager.draw_sketch_edge = Mock(side_effect=lambda *a, **kw: Mock())
        manager.refresh_camera_clipping = Mock()
        session = SketchSurfaceProjectionSession(manager, source.id, solid.id, lambda: ('closest', None),
                                                 repair_id=link['id'])
        self.addCleanup(session.close)
        session.source, session.face = key, index
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'], ELLIPTICAL_CYLINDER_COVERAGE)
        self.assertEqual(session.preview_link['id'], link['id'])
        self.assertEqual(len(session.preview), 1)
        self.assertLess(geometry.edges[0][1].length, 10. * pi)

    def test_viewport_preview_and_one_undo_use_single_coverage_edge(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, solid, source, key, face_index, receiver, _, _ = design('circle')
        graph.edit(receiver.id, parameters={'entities': []})
        baseline = graph.to_data()
        viewport = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(viewport.close)
        manager = ActionManager(viewport)
        manager.parametric_graph = graph
        manager.start_history_sketch(receiver.id)
        viewport.view_isometric()
        viewport.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, solid.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        review = SketchIntersectionReview(str, projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source, session.face = key, face_index
        session._preview_faces((face_index,))
        self.assertEqual(len(session.preview), 1)
        self.assertEqual(session.preview_link['direction_mode'], CIRCULAR_CYLINDER_COVERAGE)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(session.confirm())
        (_, saved), = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertAlmostEqual(saved.length, 10. * asin(3. / 11.), places=6)
        session.close()
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
