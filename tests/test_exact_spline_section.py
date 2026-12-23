"""Finite line-curtain intersections, pinned native chart and actual command."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import json

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_spline_section import (
    EXACT_AFFINE_CURTAIN, EXACT_SPLINE_CURTAIN_ARCHIVE, EXACT_WEIGHTED_CURTAIN, exact_line_curtain_section,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_lines,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
from test_spline_iso_vector import patch
from test_weighted_spline_projection import weighted_patch
from test_zz_split_face_projected_edges import start_line


def exact_section_fixture(weighted=True):
    top = weighted_patch(knots=True) if weighted else patch(False)
    stock = _frozen(cad.Solid.extrude(top, (0., 0., -3.)))
    guide = Feature.create('Section sketch elevation', 'datum_plane', {'origin': [0., 0., 6.]})
    cutter = start_line(guide, [(1., 2.3), (5., 3.8)])
    graph = FeatureGraph([stock, guide, cutter])
    cap = max((i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == top.geom_type),
              key=lambda i: graph.latest_solid.faces()[i].center().Z)
    return graph, stock, guide, cutter, cap


class ExactSplineSectionTest(unittest.TestCase):
    def assert_section(self, section, face, expected):
        self.assertIn(section.geom_type, (cad.GeomType.BSPLINE, cad.GeomType.BEZIER))
        self.assertTrue(section.is_valid)
        self.assertFalse(section.is_closed)
        support = BRepAdaptor_Surface(face.wrapped, True)
        for i in range(25):
            u, v = expected(i / 24.)
            witness = support.Value(u, v)
            self.assertLess(section.distance_to(cad.Vertex(*witness.Coord())), 2.e-7)
        for end in (0., 1.):
            self.assertLess(section.position_at(end).to_pnt().Distance(support.Value(*expected(end))), 2.e-7)

    def test_exact_section_clips_source_ends_and_preserves_oriented_native_trace(self):
        for weighted, face in ((False, patch(False)), (False, patch(True)),
                               (True, weighted_patch()), (True, weighted_patch(knots=True))):
            with self.subTest(weighted=weighted, geom=face.geom_type):
                before = _brep(face)
                def expected(t):
                    x = 4.2 + (1.8 - 4.2)*t
                    return x/6., (2.3 + .375*(x - 1.))/6.
                for elevation, ray in ((7., (0., 0., -1.)), (-5., (0., 0., 1.)), (2., (0., 0., 1.))):
                    line = cad.Edge.make_line((1., 2.3, elevation), (5., 3.8, elevation)).reversed()
                    section = exact_line_curtain_section(line, ray, face, weighted=weighted)
                    self.assert_section(section, face, expected)
                self.assertEqual(_brep(face), before)

    def test_transformed_chart_and_one_source_end_inside(self):
        frame = cad.Plane(origin=(21., -8., 17.), x_dir=(.8, .6, 0.), z_dir=(-.3, .4, .866025403784))
        surface = weighted_patch(knots=True).moved(frame.location)
        line = cad.Edge.make_line((3.1, 2.22, 5.), (5., 3.4, 5.)).moved(frame.location)
        section = exact_line_curtain_section(line, frame.z_dir, surface, weighted=True)
        self.assert_section(section, surface, lambda t: (
            (3.1 + (4.2 - 3.1)*t)/6., (2.22 + ((4.2 - 3.1)/(5. - 3.1))*1.18*t)/6.))

    def test_no_outside_tangent_boundary_or_nonaffine_fallback(self):
        valid = cad.Edge.make_line((1., 2.3, 5.), (5., 3.8, 5.))
        with self.assertRaisesRegex(ValueError, 'weighted chart is not affine'):
            exact_line_curtain_section(valid, (0., 0., 1.), weighted_patch(warped=True), weighted=True)
        with self.assertRaisesRegex(ValueError, 'constant spline weights'):
            exact_line_curtain_section(valid, (0., 0., 1.), weighted_patch(), weighted=False)
        with self.assertRaisesRegex(ValueError, 'straight named sketch segment'):
            exact_line_curtain_section(cad.Edge.make_circle(.5), (0., 0., 1.), patch(False), weighted=False)
        cases = (
            (((1., 1.1, 5.), (5., 1.1, 5.)), 'does not cross'),
            (((1., 1.8, 5.), (5., 1.8, 5.)), 'coincides with'),
            (((1., 1., 5.), (1.8, 1.8, 5.)), 'does not cross'),
            (((1., 2., 5.), (5., 4., 7.)), 'perpendicular'),
        )
        for (start, end), message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_line_curtain_section(cad.Edge.make_line(start, end), (0., 0., 1.), patch(False), weighted=False)

    def test_named_archive_pins_exact_method_and_uses_loss_cache_instead_of_kernel_fallback(self):
        for weighted, mode in ((False, EXACT_AFFINE_CURTAIN), (True, EXACT_WEIGHTED_CURTAIN)):
            with self.subTest(mode=mode), TemporaryDirectory() as loc:
                graph, stock, plane, cutter, cap = exact_section_fixture(weighted)
                sketch = graph.results[cutter.id]
                (name, _), = named_surface_projection_lines(sketch)
                link, preview = make_surface_projection(cutter.id, sketch, name, stock.id, graph.latest_solid, cap,
                                                        graph.body_names[stock.id], intersection=True,
                                                        exact_spline_section=True)
                self.assertEqual(link['direction_mode'], mode)
                self.assertNotIn('vector', link)
                opposite = EXACT_AFFINE_CURTAIN if weighted else EXACT_WEIGHTED_CURTAIN
                with self.assertRaises(SurfaceProjectionReferenceLost):
                    make_surface_projection(cutter.id, sketch, name, stock.id, graph.latest_solid, cap,
                                            graph.body_names[stock.id], intersection=True,
                                            exact_spline_section=True, preserve_exact_section=opposite)
                dest = Feature.create('Linked exact section', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
                built = graph.inserting(len(graph.features), [dest])
                file, downgrade = Path(loc, 'spline-section.fcad'), Path(loc, 'older-header.fcad')
                save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
                with ZipFile(file) as original, ZipFile(downgrade, 'w') as archive:
                    manifest = json.loads(original.read('manifest.json'))
                    self.assertEqual(manifest['version'], EXACT_SPLINE_CURTAIN_ARCHIVE)
                    manifest['version'] = 387
                    for member in original.namelist():
                        archive.writestr(member, json.dumps(manifest) if member == 'manifest.json' else original.read(member))
                with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                    load_snapshot(downgrade)
                loaded = load_snapshot(file, include_feature_graph=True)[-1]
                witness, edge = loaded.results[dest.id].linked_edges[0]
                self.assertEqual(witness, preview.edges[0][0])
                self.assertLess((edge.position_at(.43) - preview.edges[0][1].position_at(.43)).length, 2.e-7)
                loaded.edit(cutter.id, parameters={**cutter.parameters, 'points': {'0': [1., 1.2], '1': [5., 1.2]}})
                self.assertEqual([issue.identifier for issue in lost_projections(loaded, dest.id)], [link['id']])
                self.assertEqual(loaded.results[dest.id].linked_edges[0][0], witness)
                loaded.edit(cutter.id, parameters=cutter.parameters)
                self.assertFalse(lost_projections(loaded, dest.id))
                self.assertEqual(loaded.results[dest.id].linked_edges[0][0], witness)


class ExactSplineSectionViewportTest(unittest.TestCase):
    def test_exact_mode_commits_native_clipped_edge_in_intersection_command(self):
        from unittest.mock import patch as picked

        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, plane, cutter, cap = exact_section_fixture()
        dest = Feature.create('Exact section target sketch', 'planar_sketch', {'entities': []}, plane.id)
        graph = graph.inserting(len(graph.features), [dest])
        manager, _ = SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(dispose_viewport_test_widget, panel)

        def choose(kind, _title, *, allowed):
            item = cutter.id if kind == 'sketch_curve' else stock.id
            self.assertIn(item, allowed)
            return item

        owner.show_sketch_modifier_panel = show
        owner.choose_sketch_link_source = choose
        status = []
        owner.report_status = status.append
        self.assertTrue(owner.start_sketch_surface_projection(intersection=True), status)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        picker = panel.findChild(QtWidgets.QComboBox, 'sketchIntersectionMode')
        self.assertGreaterEqual(picker.findData('intersection_exact_spline'), 0)
        picker.setCurrentIndex(picker.findData('intersection_exact_spline'))
        baseline = graph.to_data()
        with picked.object(session, '_picked_source', return_value=next(iter(session.lines))), \
                picked.object(session, '_picked_target', return_value=cap):
            session.apply()
            session.apply()
            self.assertEqual(len(session.preview), 1)
            self.assertEqual(session.preview_link['direction_mode'], EXACT_WEIGHTED_CURTAIN)
            self.assertEqual(manager.history_edit_graph.to_data(), baseline)
            panel.apply_button.click()
        current = manager.history_edit_graph
        link, = current.feature_step(dest.id).parameters['links']
        self.assertEqual(link['direction_mode'], EXACT_WEIGHTED_CURTAIN)
        _, piece = current.results[dest.id].linked_edges[0]
        self.assertAlmostEqual(piece.position_at(0.).X, 1.8)
        self.assertAlmostEqual(piece.position_at(1.).X, 4.2)
