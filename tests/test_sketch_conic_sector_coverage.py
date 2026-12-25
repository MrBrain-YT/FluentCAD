"""Certified conic coverage clamps to regular sector limits without guessing."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_ellipse_cylinder_closest import (
    CIRCULAR_SECTOR_COVERAGE, CONIC_SECTOR_COVERAGE_ARCHIVE, ELLIPTICAL_SECTOR_COVERAGE,
    closest_conic_coverage_on_cylinder,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession, available_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_guide_path_sweep import cylinder
from test_sheet_base_flange import archive_version
from test_sketch_conic_cylinder_coverage import circle
from test_sketch_project_ellipse_cylinder import ellipse
from test_zz_sweep_native_guides import frozen


def sector_shape(low=.1, high=.58):
    return cad.Solid.make_cylinder(5., 8., cad.Plane.XY, angle=math.degrees(high-low)).rotate(
        cad.Axis.Z, math.degrees(low))


def design(kind):
    solid = frozen('Native finite cylinder sector', sector_shape())
    plane = Feature.create('Transverse plane above sector', 'datum_plane', {'origin': [0., 0., 12.]})
    entity = {'type': kind, 'center': 'x', **({'radius': 3.} if kind == 'circle'
                                             else {'radius_x': 8., 'radius_y': 3.})}
    source = Feature.create('Named conic', 'planar_sketch', {'points': {'x': ['cx', 'cy']},
                            'entities': [entity]}, plane.id)
    receiver = Feature.create('Projection sketch', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([solid, plane, source, receiver], {'cx': 11., 'cy': 0.})
    key, _ = next(iter(named_surface_projection_curves(graph.results[source.id])))
    index = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, solid, source, receiver, key, index


class ConicSectorCoverageTest(TestCase):
    def assert_exact_nearest_arc(self, source, target, result):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        for sample in np.linspace(0., 1., 45):
            vertex = cad.Vertex(*source.position_at(float(sample)))
            self.assertAlmostEqual(result.distance_to(vertex), target.distance_to(vertex), places=6)
        for sample in (0., .19, .38, .71, 1.):
            self.assertLess(target.distance_to(cad.Vertex(*result.position_at(sample))), 2.e-7)

    def test_closed_conic_clamps_axial_rim_and_angular_endpoint_and_is_rigid_equivariant(self):
        target = cylinder((.1, .58), (0., 8.))
        cases = (
            (ellipse((11., 0., 12.)), False, math.atan(3. / math.sqrt(121. - 64.))),
            (circle((11., 0., -3.)), True, math.asin(3. / 11.)),
        )
        for source, is_circle, high in cases:
            with self.subTest(circle=is_circle):
                edge = closest_conic_coverage_on_cylinder(source, target, circle=is_circle, sector=True)
                self.assert_exact_nearest_arc(source, target, edge)
                height = 0. if is_circle else 8.
                np.testing.assert_allclose(tuple(edge.position_at(0.)),
                                           (5. * math.cos(.1), 5. * math.sin(.1), height), atol=1.e-7)
                self.assertAlmostEqual(edge.length, 5. * (high-.1), places=7)
                pose = cad.Pos(4., -8., 3.) * cad.Rot(19., -11., 29.)
                moved_source, moved_target = source.reversed().moved(pose), target.moved(pose)
                moved = closest_conic_coverage_on_cylinder(moved_source, moved_target, circle=is_circle, sector=True)
                self.assert_exact_nearest_arc(moved_source, moved_target, moved)
                for station in (0., .22, .61, 1.):
                    np.testing.assert_allclose(tuple(moved.position_at(station)),
                                               tuple(edge.moved(pose).position_at(1.-station)), atol=1.e-7)

    def test_ambiguous_cut_single_point_and_full_cylinder_mismatch_fail_closed(self):
        target = cylinder((.1, .58), (0., 8.))
        bisector = math.pi + (.1 + .58) * .5
        source = circle((11. * math.cos(bisector), 11. * math.sin(bisector), 3.))
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_conic_coverage_on_cylinder(source, target, circle=True, sector=True)
        with self.assertRaisesRegex(ValueError, 'projects to a point'):
            closest_conic_coverage_on_cylinder(circle((8., -8., 3.)), target, circle=True, sector=True)
        with self.assertRaisesRegex(ValueError, 'requires an angular cylinder sector'):
            closest_conic_coverage_on_cylinder(circle((11., 0., 3.)), cylinder(), circle=True, sector=True)

    def test_link_recomputes_after_reopen_and_retains_verified_arc_at_ambiguity(self):
        for kind, expected in (('ellipse', ELLIPTICAL_SECTOR_COVERAGE), ('circle', CIRCULAR_SECTOR_COVERAGE)):
            with self.subTest(kind=kind):
                graph, solid, source, receiver, key, index = design(kind)
                link, geometry = make_surface_projection(source.id, graph.results[source.id], key, solid.id,
                                                         graph.latest_solid, index, graph.body_names[solid.id], closest=True)
                self.assertEqual(link['direction_mode'], expected)
                self.assertEqual(list(available_projection_curves(graph.results[source.id], expected)), [key])
                graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
                with TemporaryDirectory() as folder:
                    path = Path(folder, 'Exact sector coverage.fcad')
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                    self.assertEqual(archive_version(path), CONIC_SECTOR_COVERAGE_ARCHIVE)
                    restored = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(restored.to_data(), graph.to_data())
                restored.set_parameters({'cx': 13., 'cy': 0.})
                (name, update), = restored.results[receiver.id].linked_edges
                self.assertEqual(name, geometry.edges[0][0])
                self.assertLess(update.length, geometry.edges[0][1].length)
                self.assertFalse(restored.link_issues)
                cut = math.pi + (.1 + .58) * .5
                restored.set_parameters({'cx': 11. * math.cos(cut), 'cy': 11. * math.sin(cut)})
                self.assertIn('ambiguous between', restored.link_issues[receiver.id][link['id']])
                (cached_name, cache), = restored.results[receiver.id].linked_edges
                self.assertEqual(cached_name, name)
                self.assertAlmostEqual(cache.length, update.length, places=6)
                restored.set_parameters({'cx': 11., 'cy': 0.})
                self.assertFalse(restored.link_issues)
                self.assertAlmostEqual(restored.results[receiver.id].linked_edges[0][1].length,
                                       geometry.edges[0][1].length, places=6)

    def test_real_preview_commit_and_one_undo_for_sector_coverage(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, solid, source, receiver, key, index = design('ellipse')
        before = graph.to_data()
        viewport = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(viewport.close)
        manager = ActionManager(viewport)
        manager.parametric_graph = graph
        manager.start_history_sketch(receiver.id)
        viewport.view_isometric()
        viewport.show(auto_close=False)
        session = SketchSurfaceProjectionSession(manager, source.id, solid.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        panel = SketchIntersectionReview(str, projected=True)
        self.addCleanup(panel.close)
        panel.attach(session)
        session.source, session.face = key, index
        session._preview_faces((index,))
        self.assertEqual(len(session.preview), 1)
        self.assertEqual(session.preview_link['direction_mode'], ELLIPTICAL_SECTOR_COVERAGE)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(session.confirm())
        (_, edge), = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertAlmostEqual(edge.position_at(.5).Z, 8.)
        self.assertAlmostEqual(edge.length, 5. * (math.atan(3. / math.sqrt(121. - 64.))-.1), places=7)
        stored, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        session.close()
        repair = SketchSurfaceProjectionSession(manager, source.id, solid.id, lambda: ('closest', None),
                                                repair_id=stored['id'])
        self.addCleanup(repair.close)
        repair.source, repair.face = key, index
        repair._preview_faces((index,))
        self.assertEqual(repair.preview_link['id'], stored['id'])
        self.assertEqual(repair.preview_link['direction_mode'], ELLIPTICAL_SECTOR_COVERAGE)
        self.assertEqual(len(repair.preview), 1)
        repair.close()
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
