"""An eccentric transverse conic can have one exact nearest conical rim arc."""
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
    CONE_CONIC_RIM_ARCHIVE, CONE_END_RIM_COVERAGE, CONE_START_RIM_COVERAGE,
    closest_conic_on_cone_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_piecewise_cone_closest import cone
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_project_ellipse_cylinder import ellipse


def design(kind):
    stock = _frozen(cad.Solid.make_cone(4., 6., 8.))
    plane = Feature.create('Conic plane beyond cone end', 'datum_plane', {'origin': [0., 0., 'height']})
    entity = {'type': kind, 'center': 'c', **({'radius': 3.} if kind == 'circle' else {'radius_x': 8., 'radius_y': 3.})}
    source = Feature.create('Eccentric conic', 'planar_sketch', {
        'points': {'c': ['offset', 0.]}, 'entities': [entity],
    }, plane.id)
    destination = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, destination], {'height': 22., 'offset': 11.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CONE)
    return graph, stock, source, destination, key, index


class ConicConeRimTest(TestCase):
    def assert_nearest(self, source, face, result):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        for station in np.linspace(0., 1., 39):
            witness = cad.Vertex(*source.position_at(float(station)))
            self.assertAlmostEqual(result.distance_to(witness), face.distance_to(witness), places=6)
        for station in (0., .26, .49, .8, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(station))), 2.e-7)

    def test_start_and_end_rims_are_exact_for_ellipse_and_circle_with_rigid_reverse(self):
        face = cone(u=(0., math.tau), v=(0., 5.))
        for source, v, expected, angle in (
                (ellipse((11., 0., 24.)), 5., CONE_END_RIM_COVERAGE, math.atan(3./math.sqrt(121.-64.))),
                (circle((11., 0., -18.)), 0., CONE_START_RIM_COVERAGE, math.asin(3./11.))):
            with self.subTest(mode=expected):
                arc, mode = closest_conic_on_cone_rim(source, face)
                self.assertEqual(mode, expected)
                self.assert_nearest(source, face, arc)
                radius = 4. + v * math.sin(.25)
                self.assertAlmostEqual(arc.length, 2. * radius * angle, places=7)
                self.assertAlmostEqual(arc.position_at(.5).Z, v * math.cos(.25), places=7)
                pose = cad.Pos(7., -10., 4.) * cad.Rot(31., -24., 15.)
                moved_source, moved_face = source.reversed().moved(pose), face.moved(pose)
                reversed_arc, same = closest_conic_on_cone_rim(moved_source, moved_face, preserve_mode=mode)
                self.assertEqual(same, mode)
                self.assert_nearest(moved_source, moved_face, reversed_arc)
                for t in (0., .17, .51, .84, 1.):
                    np.testing.assert_allclose(tuple(reversed_arc.position_at(t)),
                                               tuple(arc.moved(pose).position_at(1.-t)), atol=2.e-7)

    def test_mixed_side_axis_contact_and_partial_face_are_rejected(self):
        face = cone(u=(0., math.tau), v=(0., 5.))
        with self.assertRaisesRegex(ValueError, 'not proven to project'):
            closest_conic_on_cone_rim(ellipse((11., 0., 2.)), face)
        with self.assertRaisesRegex(ValueError, 'touches the cone axis'):
            closest_conic_on_cone_rim(ellipse((8., 0., 22.)), face)
        with self.assertRaisesRegex(ValueError, 'uninterrupted conical'):
            closest_conic_on_cone_rim(ellipse((11., 0., 22.)), cone())
        with self.assertRaisesRegex(ValueError, 'originally selected cone rim'):
            closest_conic_on_cone_rim(circle((11., 0., -22.)), face, preserve_mode=CONE_END_RIM_COVERAGE)

    def test_archive_uses_cone_mode_and_caches_arc_if_rebuild_would_use_other_end(self):
        for kind in ('ellipse', 'circle'):
            with self.subTest(kind=kind):
                graph, stock, source, dest, key, index = design(kind)
                link, result = make_surface_projection(source.id, graph.results[source.id], key, stock.id,
                                                       graph.latest_solid, index, graph.body_names[stock.id], closest=True)
                self.assertIn(link['direction_mode'], (CONE_START_RIM_COVERAGE, CONE_END_RIM_COVERAGE))
                graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as folder:
                    path = Path(folder, 'Closest named cone rim.fcad')
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(path), CONE_CONIC_RIM_ARCHIVE)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), graph.to_data())
                reopened.set_parameters({'height': 22., 'offset': 13.})
                (identity, changed), = reopened.results[dest.id].linked_edges
                self.assertEqual(identity, result.edges[0][0])
                self.assertLess(changed.length, result.edges[0][1].length)
                self.assertFalse(reopened.link_issues)
                reopened.set_parameters({'height': -22., 'offset': 13.})
                self.assertIn('originally selected cone rim', reopened.link_issues[dest.id][link['id']])
                self.assertAlmostEqual(reopened.results[dest.id].linked_edges[0][1].length, changed.length, places=6)
                reopened.set_parameters({'height': 22., 'offset': 11.})
                self.assertFalse(reopened.link_issues)
                self.assertAlmostEqual(reopened.results[dest.id].linked_edges[0][1].length,
                                       result.edges[0][1].length, places=6)

    def test_scene_relink_preserves_cone_end_and_true_guides_then_one_undo(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, dest, key, index = design('ellipse')
        original = graph.to_data()
        viewport = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(viewport.close)
        manager = ActionManager(viewport)
        manager.parametric_graph = graph
        manager.start_history_sketch(dest.id)
        viewport.view_isometric()
        viewport.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        panel = SketchIntersectionReview(str, projected=True)
        self.addCleanup(panel.close)
        panel.attach(session)
        session.source, session.face, session.closest_guides = key, index, True
        session._preview_faces((index,))
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(session.confirm())
        saved, = manager.history_edit_graph.feature_step(dest.id).parameters['links']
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
        self.assertEqual(manager.parametric_graph.to_data(), original)
