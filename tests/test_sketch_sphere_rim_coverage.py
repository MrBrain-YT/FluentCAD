"""An eccentric conic can cover one exact native spherical latitude rim."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_conic_sphere_band import (
    SPHERE_CONIC_RIM_COVERAGE_ARCHIVE, SPHERE_LOWER_RIM_COVERAGE, SPHERE_UPPER_RIM_COVERAGE,
    closest_conic_coverage_on_sphere_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_conic_sphere_sector import face_of, sphere_sector
from test_sketch_project_ellipse_cylinder import ellipse


def design(kind):
    sphere = _frozen(sphere_sector(360., -20., 25.))
    plane = Feature.create('Plane of high conic', 'datum_plane', {'origin': [0., 0., 'height']})
    entity = {'type': kind, 'center': 'x', **({'radius': 3.} if kind == 'circle'
                                             else {'radius_x': 8., 'radius_y': 3.})}
    source = Feature.create('Named eccentric source', 'planar_sketch', {
        'points': {'x': ['offset', 0.]}, 'entities': [entity],
    }, plane.id)
    sink = Feature.create('Receiving sketch', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([sphere, plane, source, sink], {'height': 30., 'offset': 11.})
    curve, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE)
    return graph, sphere, source, sink, curve, index


class SphereRimCoverageTest(TestCase):
    def assert_nearest(self, source, face, result):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(result.is_closed)
        for sample in np.linspace(0., 1., 41):
            vertex = cad.Vertex(*source.position_at(float(sample)))
            self.assertAlmostEqual(result.distance_to(vertex), face.distance_to(vertex), places=6)
        for t in (0., .26, .7, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(t))), 2.e-7)

    def test_upper_and_lower_exact_rims_retain_extent_under_reverse_and_rigid_change(self):
        face = face_of(sphere_sector(360., -20., 25.))
        for source, lat, mode, angle in (
                (ellipse((11., 0., 30.)), 25., SPHERE_UPPER_RIM_COVERAGE, math.atan(3. / math.sqrt(121. - 64.))),
                (circle((11., 0., -30.)), -20., SPHERE_LOWER_RIM_COVERAGE, math.asin(3. / 11.))):
            with self.subTest(mode=mode):
                arc, found = closest_conic_coverage_on_sphere_rim(source, face)
                self.assertEqual(found, mode)
                self.assert_nearest(source, face, arc)
                latitude = math.radians(lat)
                self.assertAlmostEqual(arc.length, 10. * math.cos(latitude) * angle, places=7)
                self.assertAlmostEqual(arc.position_at(.45).Z, 5. * math.sin(latitude), places=7)
                shift = cad.Pos(-6., 4., 9.) * cad.Rot(20., 31., -16.)
                moved_source, moved_face = source.reversed().moved(shift), face.moved(shift)
                moved, same_mode = closest_conic_coverage_on_sphere_rim(moved_source, moved_face, preserve_mode=mode)
                self.assertEqual(same_mode, mode)
                self.assert_nearest(moved_source, moved_face, moved)
                for t in (0., .27, .54, 1.):
                    np.testing.assert_allclose(tuple(moved.position_at(t)), tuple(arc.moved(shift).position_at(1.-t)),
                                               atol=2.e-7)

    def test_angular_trim_axis_touch_latitude_transition_and_rim_switch_are_distinct(self):
        full = face_of(sphere_sector(360., -20., 25.))
        cut = face_of(sphere_sector(100., -20., 25.))
        with self.assertRaisesRegex(ValueError, 'uninterrupted longitude'):
            closest_conic_coverage_on_sphere_rim(ellipse((11., 0., 30.)), cut)
        with self.assertRaisesRegex(ValueError, 'touches the spherical polar axis'):
            closest_conic_coverage_on_sphere_rim(ellipse((8., 0., 30.)), full)
        with self.assertRaisesRegex(ValueError, 'not proven to remain beyond'):
            closest_conic_coverage_on_sphere_rim(ellipse((11., 0., 4.)), full)
        with self.assertRaisesRegex(ValueError, 'originally selected latitude rim'):
            closest_conic_coverage_on_sphere_rim(ellipse((11., 0., -30.)), full, preserve_mode=SPHERE_UPPER_RIM_COVERAGE)

    def test_archive_keeps_exact_rim_identity_after_edit_and_recovers_last_valid_arc(self):
        for kind in ('circle', 'ellipse'):
            with self.subTest(kind=kind):
                graph, sphere, source, sink, key, index = design(kind)
                link, result = make_surface_projection(source.id, graph.results[source.id], key, sphere.id,
                                                       graph.latest_solid, index, graph.body_names[sphere.id], closest=True)
                self.assertEqual(link['direction_mode'], SPHERE_UPPER_RIM_COVERAGE)
                graph.edit(sink.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as tmp:
                    file = Path(tmp, 'Exact closest spherical rim.fcad')
                    save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(file), SPHERE_CONIC_RIM_COVERAGE_ARCHIVE)
                    loaded = load_snapshot(file, include_feature_graph=True)[-1]
                self.assertEqual(loaded.to_data(), graph.to_data())
                loaded.set_parameters({'height': 30., 'offset': 13.})
                (name, arc), = loaded.results[sink.id].linked_edges
                self.assertEqual(name, result.edges[0][0])
                self.assertLess(arc.length, result.edges[0][1].length)
                self.assertFalse(loaded.link_issues)
                loaded.set_parameters({'height': -30., 'offset': 13.})
                self.assertIn('originally selected latitude rim', loaded.link_issues[sink.id][link['id']])
                (_, cached), = loaded.results[sink.id].linked_edges
                self.assertAlmostEqual(cached.length, arc.length, places=6)
                loaded.set_parameters({'height': 30., 'offset': 11.})
                self.assertFalse(loaded.link_issues)
                self.assertAlmostEqual(loaded.results[sink.id].linked_edges[0][1].length,
                                       result.edges[0][1].length, places=6)

    def test_actual_guides_show_closest_endpoint_foot_and_preview_undoes(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sphere, source, sink, key, index = design('ellipse')
        baseline = graph.to_data()
        viewport = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(viewport.close)
        manager = ActionManager(viewport)
        manager.parametric_graph = graph
        manager.start_history_sketch(sink.id)
        viewport.view_isometric()
        viewport.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, sphere.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        review = SketchIntersectionReview(str, projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source, session.face = key, index
        session.closest_guides = True
        with patch.object(manager, 'draw_sketch_edge', wraps=manager.draw_sketch_edge) as actors:
            session._preview_faces((index,))
            guides = [call.args[0] for call in actors.call_args_list if call.args[1] == '#85b6cf']
        self.assertEqual(session.preview_link['direction_mode'], SPHERE_UPPER_RIM_COVERAGE)
        self.assertEqual(len(guides), 1)
        guide, = guides
        start = session.lines[key].position_at(0.)
        self.assertLess((guide.position_at(0.) - start).length, 1.e-7)
        self.assertAlmostEqual(guide.length, graph.latest_solid.faces()[index].distance_to(cad.Vertex(*start)), places=6)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(session.confirm())
        (_, edge), = manager.history_edit_graph.results[sink.id].linked_edges
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        session.close()
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
