"""Exact toroidal-sector covers prove both azimuth and tube-angle clamps."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_conic_torus_rim import (
    TORUS_SECTOR_END_RIM_COVERAGE, TORUS_SECTOR_RIM_ARCHIVE, TORUS_SECTOR_START_RIM_COVERAGE,
    closest_conic_on_torus_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_piecewise_torus_closest import torus
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_project_ellipse_cylinder import ellipse
from test_zz_sweep_native_guides import frozen

U0, U1 = .1, .62
V0, V1 = .4, 1.05


def design(kind):
    solid = cad.Solid.make_torus(8., 2., start_angle=math.degrees(V0), end_angle=math.degrees(V1),
                                 major_angle=math.degrees(U1-U0)).rotate(cad.Axis.Z, math.degrees(U0))
    stock = frozen('Trimmed ring torus sector', solid)
    plane = Feature.create('Transverse plane', 'datum_plane', {'origin': [0., 0., .9]})
    sizes = {'radius': 3.} if kind == 'circle' else {'radius_x': 8., 'radius_y': 3.}
    source = Feature.create('Named eccentric conic', 'planar_sketch', {
        'points': {'o': ['cx', 'cy']}, 'entities': [{'type': kind, 'center': 'o', **sizes}],
    }, plane.id)
    receiver = Feature.create('Projected curve', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, receiver], {'cx': 23., 'cy': 0.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.TORUS)
    return graph, stock, source, receiver, key, index


class TorusSectorRimCoverageTest(TestCase):
    def assert_nearest(self, source, result, face):
        self.assertTrue(result.is_valid)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(result.is_closed)
        for t in np.linspace(0., 1., 47):
            vertex = cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(result.distance_to(vertex), face.distance_to(vertex), places=6)
        for t in (0., .21, .58, .91, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(t))), 2.e-7)

    def test_exact_two_axis_clamps_and_directed_arc_under_rigid_motion(self):
        face = torus((U0, U1), (V0, V1))
        for source, tube, mode, high in (
                (ellipse((23., 0., .9)), V0, TORUS_SECTOR_START_RIM_COVERAGE, math.atan(3./math.sqrt(23.**2-8.**2))),
                (circle((23., 0., 80.)), V1, TORUS_SECTOR_END_RIM_COVERAGE, math.asin(3./23.))):
            with self.subTest(mode=mode):
                result, chosen = closest_conic_on_torus_rim(source, face, sector=True)
                self.assertEqual(chosen, mode)
                self.assert_nearest(source, result, face)
                ring_radius = 8. + 2. * math.cos(tube)
                expected = (ring_radius * math.cos(U0), ring_radius * math.sin(U0), 2. * math.sin(tube))
                np.testing.assert_allclose(tuple(result.position_at(0.)), expected, atol=1.e-7)
                self.assertAlmostEqual(result.length, ring_radius * (high-U0), places=7)
                pose = cad.Pos(-9., 8., 17.) * cad.Rot(22., -37., 41.)
                moved_source, moved_face = source.reversed().moved(pose), face.moved(pose)
                reversed_result, _ = closest_conic_on_torus_rim(moved_source, moved_face, sector=True, preserve_mode=mode)
                self.assert_nearest(moved_source, reversed_result, moved_face)
                for t in (0., .16, .42, .72, 1.):
                    np.testing.assert_allclose(tuple(reversed_result.position_at(t)),
                                               tuple(result.moved(pose).position_at(1.-t)), atol=2.e-7)

    def test_periodic_gap_negative_depth_and_untrimmed_faces_refused(self):
        target = torus((U0, U1), (V0, V1))
        for phase, message in ((math.pi+(U0+U1)*.5, 'ambiguous between'),
                               (math.radians(-105.), 'beyond the proven meridian clamp')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                source = circle((23. * math.cos(phase), 23. * math.sin(phase), 9.))
                closest_conic_on_torus_rim(source, target, sector=True)
        with self.assertRaisesRegex(ValueError, 'requires finite azimuth and tube-angle trims'):
            closest_conic_on_torus_rim(circle((23., 0., 1.)), torus((0., math.tau), (V0, V1)), sector=True)
        with self.assertRaisesRegex(ValueError, 'not proven to project'):
            closest_conic_on_torus_rim(ellipse((23., 0., 10.)), target, sector=True)

    def test_archive_reopens_tuple_of_modes_and_retains_the_arc_on_azimuth_tie(self):
        for kind in ('ellipse', 'circle'):
            with self.subTest(kind=kind):
                graph, stock, source, receiver, key, index = design(kind)
                link, geometry = make_surface_projection(source.id, graph.results[source.id], key, stock.id,
                                                         graph.latest_solid, index, graph.body_names[stock.id], closest=True)
                self.assertEqual(link['direction_mode'], TORUS_SECTOR_START_RIM_COVERAGE)
                graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as folder:
                    name = Path(folder, 'Trimmed torus sector projection.fcad')
                    save_snapshot(name, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(name), TORUS_SECTOR_RIM_ARCHIVE)
                    reopened = load_snapshot(name, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), graph.to_data())
                reopened.set_parameters({'cx': 25., 'cy': 0.})
                (name, shorter), = reopened.results[receiver.id].linked_edges
                self.assertEqual(name, geometry.edges[0][0])
                self.assertLess(shorter.length, geometry.edges[0][1].length)
                azimuth_cut = math.pi + (U0+U1)*.5
                reopened.set_parameters({'cx': 23.*math.cos(azimuth_cut), 'cy': 23.*math.sin(azimuth_cut)})
                self.assertIn('ambiguous between', reopened.link_issues[receiver.id][link['id']])
                (cached_id, cached), = reopened.results[receiver.id].linked_edges
                self.assertEqual(cached_id, name)
                self.assertAlmostEqual(cached.length, shorter.length, places=6)
                reopened.set_parameters({'cx': 23., 'cy': 0.})
                self.assertFalse(reopened.link_issues)
                self.assertAlmostEqual(reopened.results[receiver.id].linked_edges[0][1].length,
                                       geometry.edges[0][1].length, places=6)

    def test_real_viewport_relink_and_one_undo_keep_reviewed_exact_arc(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, receiver, key, index = design('ellipse')
        baseline = graph.to_data()
        scene = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.parametric_graph = graph
        manager.start_history_sketch(receiver.id)
        scene.view_isometric()
        scene.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        panel = SketchIntersectionReview(str, projected=True)
        self.addCleanup(panel.close)
        panel.attach(session)
        session.source, session.face, session.closest_guides = key, index, True
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'], TORUS_SECTOR_START_RIM_COVERAGE)
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(session.confirm())
        saved, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        session.close()
        edit = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None),
                                               repair_id=saved['id'])
        self.addCleanup(edit.close)
        edit.source, edit.face = key, index
        edit._preview_faces((index,))
        self.assertEqual(edit.preview_link['id'], saved['id'])
        self.assertEqual(edit.preview_link['direction_mode'], saved['direction_mode'])
        edit.close()
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
