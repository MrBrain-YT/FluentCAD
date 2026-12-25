"""Native toroidal rim coverage keeps one proven finite tube-angle endpoint."""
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
    TORUS_CONIC_RIM_ARCHIVE, TORUS_END_RIM_COVERAGE, TORUS_START_RIM_COVERAGE, closest_conic_on_torus_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_piecewise_torus_closest import torus
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_project_ellipse_cylinder import ellipse
from test_zz_sweep_native_guides import frozen


V0, V1 = .4, 1.05


def design(kind):
    body = cad.Solid.make_torus(8., 2., start_angle=math.degrees(V0), end_angle=math.degrees(V1))
    stock = frozen('Native toroidal tube trim', body)
    plane = Feature.create('Transverse source', 'datum_plane', {'origin': [0., 0., 'height']})
    shape = {'radius': 3.} if kind == 'circle' else {'radius_x': 8., 'radius_y': 3.}
    source = Feature.create('Named conic', 'planar_sketch', {'points': {'c': ['offset', 0.]},
                            'entities': [{'type': kind, 'center': 'c', **shape}]}, plane.id)
    receiver = Feature.create('Linked rim coverage', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, receiver], {'height': .9, 'offset': 23.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.TORUS)
    return graph, stock, source, receiver, key, index


class ConicTorusRimCoverageTest(TestCase):
    def assert_nearest(self, source, face, result):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        for station in np.linspace(0., 1., 37):
            vertex = cad.Vertex(*source.position_at(float(station)))
            self.assertAlmostEqual(result.distance_to(vertex), face.distance_to(vertex), places=6)
        for t in (0., .2, .48, .73, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(t))), 2.e-7)

    def test_both_tube_ends_have_exact_rims_with_reverse_and_rigid_rotation(self):
        face = torus((0., math.tau), (V0, V1))
        cases = (
            (ellipse((23., 0., .9)), V0, TORUS_START_RIM_COVERAGE, math.atan(3./math.sqrt(23.**2-8.**2))),
            (circle((23., 0., 80.)), V1, TORUS_END_RIM_COVERAGE, math.asin(3./23.)),
        )
        for source, station, expected, half_angle in cases:
            with self.subTest(mode=expected):
                edge, mode = closest_conic_on_torus_rim(source, face)
                self.assertEqual(mode, expected)
                self.assert_nearest(source, face, edge)
                self.assertAlmostEqual(edge.length, 2. * (8. + 2. * math.cos(station)) * half_angle, places=7)
                self.assertAlmostEqual(edge.position_at(.5).Z, 2. * math.sin(station), places=7)
                pose = cad.Pos(6., -11., 4.) * cad.Rot(19., 33., -21.)
                carried, still = closest_conic_on_torus_rim(source.reversed().moved(pose), face.moved(pose),
                                                             preserve_mode=mode)
                self.assertEqual(still, expected)
                self.assert_nearest(source.reversed().moved(pose), face.moved(pose), carried)
                for t in (0., .16, .59, 1.):
                    np.testing.assert_allclose(tuple(carried.position_at(t)), tuple(edge.moved(pose).position_at(1.-t)),
                                               atol=1.e-7)

    def test_mixed_rim_axis_contact_and_meridian_tie_are_not_guessed(self):
        face = torus((0., math.tau), (V0, V1))
        with self.assertRaisesRegex(ValueError, 'not proven to project'):
            closest_conic_on_torus_rim(ellipse((23., 0., 10.)), face)
        with self.assertRaisesRegex(ValueError, 'touches the torus axis'):
            closest_conic_on_torus_rim(ellipse((8., 0., .9)), face)
        ambiguous = cad.Edge.make_circle(1., plane=cad.Plane((3., 0., -4.4)))
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_conic_on_torus_rim(ambiguous, face)
        with self.assertRaisesRegex(ValueError, 'complete azimuth'):
            closest_conic_on_torus_rim(circle((23., 0., .9)), torus(v=(V0, V1)))
        with self.assertRaisesRegex(ValueError, 'originally selected toroidal rim'):
            closest_conic_on_torus_rim(circle((23., 0., 80.)), face, preserve_mode=TORUS_START_RIM_COVERAGE)

    def test_native_link_archive_caches_at_rim_switch_and_regains_identical_arc(self):
        for kind in ('ellipse', 'circle'):
            with self.subTest(kind=kind):
                graph, stock, source, receiver, key, index = design(kind)
                link, expected = make_surface_projection(source.id, graph.results[source.id], key, stock.id,
                                                         graph.latest_solid, index, graph.body_names[stock.id], closest=True)
                self.assertEqual(link['direction_mode'], TORUS_START_RIM_COVERAGE)
                graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as folder:
                    path = Path(folder, 'Closely linked exact toroidal tube rim.fcad')
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(path), TORUS_CONIC_RIM_ARCHIVE)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), graph.to_data())
                reopened.set_parameters({'height': .9, 'offset': 25.})
                (identity, shrunk), = reopened.results[receiver.id].linked_edges
                self.assertEqual(identity, expected.edges[0][0])
                self.assertLess(shrunk.length, expected.edges[0][1].length)
                reopened.set_parameters({'height': 80., 'offset': 25.})
                self.assertIn('originally selected toroidal rim', reopened.link_issues[receiver.id][link['id']])
                self.assertAlmostEqual(reopened.results[receiver.id].linked_edges[0][1].length, shrunk.length, places=6)
                reopened.set_parameters({'height': .9, 'offset': 23.})
                self.assertFalse(reopened.link_issues)
                self.assertAlmostEqual(reopened.results[receiver.id].linked_edges[0][1].length,
                                       expected.edges[0][1].length, places=6)

    def test_real_viewport_guide_relink_mode_and_single_undo(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, receiver, key, index = design('ellipse')
        baseline = graph.to_data()
        viewport = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(viewport.close)
        manager = ActionManager(viewport)
        manager.parametric_graph = graph
        manager.start_history_sketch(receiver.id)
        viewport.view_isometric()
        viewport.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        review = SketchIntersectionReview(str, projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source, session.face, session.closest_guides = key, index, True
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'], TORUS_START_RIM_COVERAGE)
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(session.confirm())
        saved, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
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
