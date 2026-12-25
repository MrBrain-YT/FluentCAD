"""Exact finite conical-sector rim coverage with signed meridian bounds."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_conic_cone_rim import (
    CONE_SECTOR_END_RIM_COVERAGE, CONE_SECTOR_RIM_ARCHIVE, CONE_SECTOR_RIM_MODES,
    closest_conic_on_cone_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_piecewise_cone_closest import cone
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_project_ellipse_cylinder import ellipse


LOW, HIGH = .1, .61


def design(kind):
    solid = cad.Solid.make_cone(4., 6., 8., angle=math.degrees(HIGH-LOW)).rotate(cad.Axis.Z, math.degrees(LOW))
    stock = _frozen(solid)
    plane = Feature.create('Late conic', 'datum_plane', {'origin': [0., 0., 24.]})
    entity = {'type': kind, 'center': 'o', **({'radius': 3.} if kind == 'circle' else {'radius_x': 8., 'radius_y': 3.})}
    source = Feature.create('Named transverse conic', 'planar_sketch', {
        'points': {'o': ['cx', 'cy']}, 'entities': [entity],
    }, plane.id)
    destination = Feature.create('Projected conic on sector', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, destination], {'cx': 11., 'cy': 0.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CONE)
    return graph, stock, source, destination, key, index


class ConeSectorRimCoverageTest(TestCase):
    def assert_nearest_arc(self, source, face, edge):
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(edge.is_closed)
        self.assertTrue(edge.is_valid)
        for t in np.linspace(0., 1., 39):
            point = cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(edge.distance_to(point), face.distance_to(point), places=6)
        for t in (0., .27, .56, .8, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 2.e-7)

    def test_growing_and_shrinking_sectors_clamp_exact_end_radius_azimuth_and_height(self):
        for semi, src, angle in (
                (.25, ellipse((11., 0., 25.)), math.atan(3. / math.sqrt(121. - 64.))),
                (-.25, circle((11., 0., 25.)), math.asin(3./11.))):
            with self.subTest(semi=semi):
                face = cone((LOW, HIGH), (0., 5.), semi=semi)
                edge, mode = closest_conic_on_cone_rim(src, face, sector=True)
                self.assertEqual(mode, CONE_SECTOR_END_RIM_COVERAGE)
                self.assert_nearest_arc(src, face, edge)
                radius = 4. + 5. * math.sin(semi)
                np.testing.assert_allclose(tuple(edge.position_at(0.)),
                                           (radius * math.cos(LOW), radius * math.sin(LOW), 5. * math.cos(semi)),
                                           atol=2.e-7)
                self.assertAlmostEqual(edge.length, radius * (angle-LOW), places=7)
                pose = cad.Pos(4., -8., 9.) * cad.Rot(23., 11., -31.)
                carried_source, carried_face = src.reversed().moved(pose), face.moved(pose)
                carried, same_mode = closest_conic_on_cone_rim(
                    carried_source, carried_face, sector=True, preserve_mode=mode)
                self.assertEqual(same_mode, mode)
                self.assert_nearest_arc(carried_source, carried_face, carried)
                for t in (0., .31, .72, 1.):
                    np.testing.assert_allclose(tuple(carried.position_at(t)),
                                               tuple(edge.moved(pose).position_at(1.-t)), atol=2.e-7)

    def test_ambiguity_meridian_overrun_and_unproven_end_stay_distinct(self):
        face = cone((LOW, HIGH), (0., 5.))
        cut = math.pi + .5 * (LOW + HIGH)
        for angle, message in ((cut, 'ambiguous between'), (math.radians(-106.), 'beyond the proven meridian clamp')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                closest_conic_on_cone_rim(circle((14. * math.cos(angle), 14. * math.sin(angle), 20.)),
                                         face, sector=True)
        with self.assertRaisesRegex(ValueError, 'not proven to project'):
            closest_conic_on_cone_rim(ellipse((11., 0., 2.)), face, sector=True)
        with self.assertRaisesRegex(ValueError, 'requires an angularly trimmed side'):
            closest_conic_on_cone_rim(ellipse((11., 0., 24.)), cone((0., math.tau)), sector=True)

    def test_archive_and_exact_link_do_not_choose_a_branch_on_the_missing_angle(self):
        for kind in ('ellipse', 'circle'):
            with self.subTest(kind=kind):
                graph, stock, source, destination, key, index = design(kind)
                link, result = make_surface_projection(source.id, graph.results[source.id], key, stock.id,
                                                       graph.latest_solid, index, graph.body_names[stock.id], closest=True)
                self.assertIn(link['direction_mode'], CONE_SECTOR_RIM_MODES)
                graph.edit(destination.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as folder:
                    path = Path(folder, 'Cone sector rim coverage.fcad')
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(path), CONE_SECTOR_RIM_ARCHIVE)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), graph.to_data())
                reopened.set_parameters({'cx': 13., 'cy': 0.})
                (name, live), = reopened.results[destination.id].linked_edges
                self.assertEqual(name, result.edges[0][0])
                self.assertLess(live.length, result.edges[0][1].length)
                cut = math.pi + .5 * (LOW + HIGH)
                reopened.set_parameters({'cx': 11.*math.cos(cut), 'cy': 11.*math.sin(cut)})
                self.assertIn('ambiguous between', reopened.link_issues[destination.id][link['id']])
                (cached_name, cached), = reopened.results[destination.id].linked_edges
                self.assertEqual(cached_name, name)
                self.assertAlmostEqual(cached.length, live.length, places=6)
                reopened.set_parameters({'cx': 11., 'cy': 0.})
                self.assertFalse(reopened.link_issues)
                self.assertAlmostEqual(reopened.results[destination.id].linked_edges[0][1].length,
                                       result.edges[0][1].length, places=6)

    def test_native_preview_relink_and_undo_do_not_change_sector_kind(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, destination, key, index = design('ellipse')
        baseline = graph.to_data()
        scene = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.parametric_graph = graph
        manager.start_history_sketch(destination.id)
        scene.view_isometric()
        scene.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        panel = SketchIntersectionReview(str, projected=True)
        self.addCleanup(panel.close)
        panel.attach(session)
        session.source, session.face, session.closest_guides = key, index, True
        session._preview_faces((index,))
        self.assertIn(session.preview_link['direction_mode'], CONE_SECTOR_RIM_MODES)
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(session.confirm())
        saved, = manager.history_edit_graph.feature_step(destination.id).parameters['links']
        session.close()
        repair = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None),
                                                 repair_id=saved['id'])
        self.addCleanup(repair.close)
        repair.source, repair.face = key, index
        repair._preview_faces((index,))
        self.assertEqual(repair.preview_link['id'], saved['id'])
        self.assertEqual(repair.preview_link['direction_mode'], saved['direction_mode'])
        repair.close()
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
