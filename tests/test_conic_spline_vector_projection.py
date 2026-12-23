"""Preserve native conic loci, traversal and pinned chart through directed projection."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_iso_vector import (
    CONIC_AFFINE_VECTOR_MODE, CONIC_SPLINE_VECTOR_ARCHIVE, CONIC_WEIGHTED_VECTOR_MODE,
    project_line_to_spline_iso,
)
from test_round_face_modifications import _frozen
from test_spline_iso_vector import patch
from test_weighted_spline_projection import weighted_patch


def ellipse_features(target):
    stock = _frozen(cad.Solid.extrude(target, (0., 0., -3.)))
    plane = Feature.create('Conic elevation', 'datum_plane', {'origin': [0., 0., 5.]})
    entity = {'type': 'ellipse', 'center': 'o', 'radius_x': .56, 'radius_y': .36, 'rotation': 27.}
    source = Feature.create('Closed tilted ellipse', 'planar_sketch',
                            {'points': {'o': [3., 3.]}, 'entities': [entity]}, plane.id)
    graph = FeatureGraph([stock, plane, source])
    cap = max((i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == target.geom_type),
              key=lambda i: graph.latest_solid.faces()[i].center().Z)
    return graph, stock, plane, source, cap


class ConicSplineVectorTest(unittest.TestCase):
    def assert_locus(self, source, result, target):
        self.assertTrue(result.is_valid)
        self.assertEqual(result.is_closed, source.is_closed)
        self.assertIn(result.geom_type, (cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
        support = BRepAdaptor_Surface(target.wrapped, True)
        for i in range(25):
            p = source.position_at(i / 24.)
            witness = support.Value(p.X / 6., p.Y / 6.)
            self.assertLess(result.distance_to(cad.Vertex(*witness.Coord())), 2.e-7)
            self.assertGreater(p.Z, witness.Z())
            q = result.position_at(i / 24.)
            self.assertLess(source.distance_to(cad.Vertex(q.X, q.Y, p.Z)), 2.e-7)
        for station in (0., 1.):
            p = source.position_at(station)
            self.assertLess(result.position_at(station).to_pnt().Distance(support.Value(p.X/6., p.Y/6.)), 2.e-7)
        # Native conic conversion may change parameterization but not
        # traversal. Near the seam a forward and reverse tangent differ.
        p, q = source.position_at(0.), source.position_at(.002)
        a, b = result.position_at(0.), result.position_at(.002)
        self.assertGreater((q.X - p.X) * (b.X - a.X) + (q.Y - p.Y) * (b.Y - a.Y), 0.)

    def test_exact_fully_closed_and_reversed_open_conics_on_all_chart_combinations(self):
        plane = cad.Plane(origin=(3., 3., 5.), x_dir=(.8, .6, 0.))
        inputs = (cad.Edge.make_circle(.43, plane), cad.Edge.make_circle(.58, plane, 22., 241.).reversed(),
                  cad.Edge.make_ellipse(.56, .36, plane).reversed(),
                  cad.Edge.make_ellipse(.56, .36, plane, 21., 222.).reversed())
        for weighted, target in ((False, patch(False)), (False, patch(True)),
                                 (True, weighted_patch()), (True, weighted_patch(knots=True))):
            for source in inputs:
                with self.subTest(weighted=weighted, target=target.geom_type, source=source.geom_type,
                                  closed=source.is_closed):
                    result = project_line_to_spline_iso(source, target, (0., 0., -1.),
                                                        weighted_chart=weighted, conic_source=True)
                    self.assert_locus(source, result, target)

    def test_native_trim_uses_homogeneous_subdivision_not_false_control_hull_rejection(self):
        face = weighted_patch(knots=True)
        circle = cad.Edge.make_circle(.95, cad.Plane(origin=(3., 3., 5.)))
        self.assertTrue(any(p.X < 1.8 or p.X > 4.2 or p.Y < 1.8 or p.Y > 4.2
                            for span in _convert_edge(circle) for p in span.poles))
        self.assert_locus(circle, project_line_to_spline_iso(circle, face, (0., 0., -1.),
                                                            weighted_chart=True, conic_source=True), face)
        overrun = cad.Edge.make_circle(1.201, cad.Plane(origin=(3., 3., 5.)))
        with self.assertRaisesRegex(ValueError, 'finite native spline trim'):
            project_line_to_spline_iso(overrun, face, (0., 0., -1.), weighted_chart=True, conic_source=True)

    def test_conic_has_no_legacy_fallback_no_backwards_or_edge_on_projection(self):
        target = weighted_patch()
        circle = cad.Edge.make_circle(.4, cad.Plane(origin=(3., 3., 5.)))
        with self.assertRaisesRegex(ValueError, 'line or native source spline'):
            project_line_to_spline_iso(circle, target, (0., 0., -1.), weighted_chart=True)
        with self.assertRaisesRegex(ValueError, 'first-forward'):
            project_line_to_spline_iso(circle, target, (0., 0., 1.), weighted_chart=True, conic_source=True)
        with self.assertRaisesRegex(ValueError, 'edge-on'):
            project_line_to_spline_iso(circle, target, (1., 0., 0.), weighted_chart=True, conic_source=True)
        with self.assertRaisesRegex(ValueError, 'native circular or elliptical'):
            project_line_to_spline_iso(cad.Edge.make_line((2., 2., 5.), (4., 4., 5.)), target,
                                       (0., 0., -1.), weighted_chart=True, conic_source=True)
        with self.assertRaisesRegex(ValueError, 'weighted chart is not affine'):
            project_line_to_spline_iso(circle, weighted_patch(warped=True), (0., 0., -1.),
                                       weighted_chart=True, conic_source=True)

    def test_link_pin_archive_loss_and_geometry_recovery_for_closed_ellipse(self):
        for target, mode in ((patch(False), CONIC_AFFINE_VECTOR_MODE),
                             (weighted_patch(knots=True), CONIC_WEIGHTED_VECTOR_MODE)):
            with self.subTest(mode=mode), TemporaryDirectory() as loc:
                graph, stock, plane, source, cap = ellipse_features(target)
                sketch = graph.results[source.id]
                (name, original), = named_surface_projection_curves(sketch)
                link, geometry = make_surface_projection(source.id, sketch, name, stock.id, graph.latest_solid, cap,
                                                         graph.body_names[stock.id], (0., 0., -1.))
                self.assertEqual(link['direction_mode'], mode)
                self.assert_locus(original, geometry.edges[0][1], graph.latest_solid.faces()[cap])
                with self.assertRaises(SurfaceProjectionReferenceLost):
                    opposite = CONIC_AFFINE_VECTOR_MODE if mode == CONIC_WEIGHTED_VECTOR_MODE else CONIC_WEIGHTED_VECTOR_MODE
                    make_surface_projection(source.id, sketch, name, stock.id, graph.latest_solid, cap,
                                            graph.body_names[stock.id], (0., 0., -1.), preserve_affine_spline=opposite)
                sketch_step = Feature.create('Linked conic image', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
                built = graph.inserting(len(graph.features), [sketch_step])
                good, old = Path(loc, 'conic.fcad'), Path(loc, 'old.fcad')
                save_snapshot(good, built.latest_solid, [], [], feature_graph=built)
                with ZipFile(good) as archive, ZipFile(old, 'w') as downgrade:
                    manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual(manifest['version'], CONIC_SPLINE_VECTOR_ARCHIVE)
                    manifest['version'] = 387
                    for member in archive.namelist():
                        downgrade.writestr(member, json.dumps(manifest) if member == 'manifest.json' else archive.read(member))
                with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                    load_snapshot(old)
                loaded = load_snapshot(good, include_feature_graph=True)[-1]
                witness, closed = loaded.results[sketch_step.id].linked_edges[0]
                self.assertEqual(witness, geometry.edges[0][0])
                self.assertTrue(closed.is_closed)
                loaded.edit(source.id, parameters={**source.parameters, 'points': {'o': [4.1, 3.]}})
                (issue,) = lost_projections(loaded, sketch_step.id)
                self.assertEqual(issue.identifier, link['id'])
                self.assertTrue(loaded.results[sketch_step.id].linked_edges[0][1].is_closed)
                loaded.edit(source.id, parameters=source.parameters)
                self.assertFalse(lost_projections(loaded, sketch_step.id))
                self.assertEqual(loaded.results[sketch_step.id].linked_edges[0][0], witness)


class ConicSplineRelinkViewportTest(unittest.TestCase):
    def test_viewport_relink_filters_linear_sources_and_repairs_only_on_apply(self):
        from unittest.mock import patch as picked

        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, plane, source, cap = ellipse_features(weighted_patch(knots=True))
        replacement = Feature.create('Alternative conic', 'planar_sketch',
            {'points': {'o': [3.1, 3.1]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': .4}]}, plane.id)
        line = Feature.create('Ineligible line', 'planar_sketch',
            {'points': {'p': [2., 2.], 'q': [4., 4.]}, 'entities': [{'type': 'line', 'points': ['p', 'q']}]}, plane.id)
        sketch = graph.results[source.id]
        (name, _), = named_surface_projection_curves(sketch)
        link, _ = make_surface_projection(source.id, sketch, name, stock.id, graph.latest_solid, cap,
                                          graph.body_names[stock.id], (0., 0., -1.))
        destination = Feature.create('Projection to relink', 'planar_sketch',
                                     {'entities': [], 'links': [link]}, plane.id)
        broken = graph.inserting(len(graph.features), [replacement, line, destination])
        broken.edit(source.id, parameters={**source.parameters, 'points': {'o': [4.1, 3.]}})
        self.assertTrue(lost_projections(broken, destination.id))
        manager, _ = SketchSceneConstraintsTest.viewport(self, destination, broken)
        owner = IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(dispose_viewport_test_widget, panel)

        owner.show_sketch_modifier_panel = show

        def choose(kind, _title, *, allowed):
            if kind == 'sketch_curve':
                self.assertIn(replacement.id, allowed)
                self.assertNotIn(line.id, allowed)
                return replacement.id
            self.assertIn(stock.id, allowed)
            return stock.id

        owner.choose_sketch_link_source = choose
        status = []
        owner.report_status = status.append
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']), status)
        session = manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        with picked.object(session, '_picked_source', return_value=next(iter(session.lines))), \
                picked.object(session, '_picked_target', return_value=cap):
            session.apply()
            session.apply()
            self.assertEqual(len(session.preview), 1)
            self.assertEqual(session.preview_link['direction_mode'], CONIC_WEIGHTED_VECTOR_MODE)
            self.assertTrue(lost_projections(manager.history_edit_graph, destination.id))
            owner.sketch_modifier_panel.apply_button.click()
        fixed = manager.history_edit_graph
        self.assertFalse(lost_projections(fixed, destination.id))
        repaired, = fixed.feature_step(destination.id).parameters['links']
        self.assertEqual(repaired['id'], link['id'])
        self.assertEqual(repaired['source_id'], replacement.id)
        self.assertEqual(repaired['vector'], link['vector'])
        self.assertTrue(fixed.results[destination.id].linked_edges[0][1].is_closed)
