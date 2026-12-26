"""Only a complete analytically identical conic is redundant in a face seed."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.sketch_automatic_projection import (
    _is_same_complete_projected_boundary, project_coplanar_sketch_edges, project_reference_face_edges,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(kind, *, mismatch=False):
    base_plane = Feature.create('Stock sketch plane', 'datum_plane', {})
    conic = ({'type': 'circle', 'center': 'p', 'radius': 5.} if kind == 'circle'
             else {'type': 'ellipse', 'center': 'p', 'radius_x': 5., 'radius_y': 3., 'rotation': 21.})
    outline = Feature.create('Actual stock contour', 'planar_sketch',
                             {'points': {'p': [0., 0.]}, 'entities': [conic]}, base_plane.id)
    stock = Feature.create('Exact round stock', 'extrude', {'distance': 6., 'operation': 'new_body'}, outline.id)
    base = FeatureGraph([base_plane, outline, stock])
    shape = base.latest_solid
    cap, = [index for index, face in enumerate(shape.faces())
            if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z > .99999]
    frame = Feature.create('Coplanar working plane', 'datum_plane',
                           {'origin': list(shape.faces()[cap].center())})
    duplicate = {**conic, 'rotation': 201. + (12. if mismatch else 0.)} if kind == 'ellipse' else conic
    guide = Feature.create('Visible boundary match plus separate circle', 'planar_sketch', {
        'points': {'p': [.1 if mismatch and kind == 'circle' else 0., 0.], 'q': [18., 2.]},
        'entities': [duplicate, {'type': 'circle', 'center': 'q', 'radius': 2.}],
    }, frame.id)
    graph = base.inserting(len(base.features), [frame, guide])
    return graph, stock, guide, cap


class RoundProjectionDuplicateTest(TestCase):
    def test_native_full_conic_matching_ignores_only_seam_and_unoriented_axis(self):
        for kind in ('circle', 'ellipse'):
            with self.subTest(kind=kind):
                if kind == 'circle':
                    first = cad.Edge.make_circle(3.)
                    equivalent = cad.Edge.make_circle(3., cad.Plane.XY.rotated((0., 0., 43.))).reversed()
                    partial = cad.Edge.make_circle(3., start_angle=12., end_angle=317.)
                    wrong = cad.Edge.make_circle(3., cad.Plane.XZ)
                else:
                    first = cad.Edge.make_ellipse(5., 3., cad.Plane.XY)
                    equivalent = cad.Edge.make_ellipse(5., 3., cad.Plane.XY.rotated((0., 0., 180.))).reversed()
                    partial = cad.Edge.make_ellipse(5., 3., cad.Plane.XY, 20., 350.)
                    wrong = cad.Edge.make_ellipse(5., 3., cad.Plane.XY.rotated((0., 0., 13.)))
                self.assertTrue(_is_same_complete_projected_boundary(first, equivalent))
                for other in (partial, wrong, first.translate((3.e-8, 0., 0.))):
                    self.assertFalse(_is_same_complete_projected_boundary(first, other))

    def test_exact_circle_and_ellipse_preserve_the_face_reply_but_crossings_remain_atomic(self):
        for kind in ('circle', 'ellipse'):
            for mismatch in (False, True):
                with self.subTest(kind=kind, mismatch=mismatch):
                    graph, stock, guide, cap = design(kind, mismatch=mismatch)
                    ref = make_reference(stock.id, graph.latest_solid, 'face', cap, graph.body_names[stock.id])
                    support = Feature.create('Support from exact cap', 'datum_plane', {'face': ref}, stock.id)
                    target = Feature.create('Receiving sketch', 'planar_sketch', {'entities': []}, support.id)
                    draft = graph.inserting(len(graph.features), [support, target])
                    base = project_reference_face_edges(draft, target.id, support)
                    self.assertIsNot(base, False)
                    original = base.feature_step(target.id).parameters['links']
                    merged = project_coplanar_sketch_edges(base, target.id, [(guide.id, 0), (guide.id, 1)])
                    self.assertEqual(len(base.results[target.id].linked_edges), 1)
                    if mismatch:
                        self.assertIs(merged, False)
                        continue
                    self.assertIsNot(merged, False)
                    result = merged.feature_step(target.id).parameters['links']
                    self.assertEqual(result[:-1], original)
                    self.assertEqual(result[-1]['source_id'], guide.id)
                    self.assertEqual(len(merged.results[target.id].linked_edges), 2)
                    self.assertIs(project_coplanar_sketch_edges(base, target.id, [(guide.id, 0)]), False)

    def test_native_ellipse_cap_keeps_exact_owner_alongside_the_independent_circle_after_reopen(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)
        graph, stock, guide, cap = design('ellipse')
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.camera_position = [(1., -2., 65.), (1., -2., 2.), (0., 1., 0.)]
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 26.
        plotter.show(auto_close=False)
        manager.show_browser_sketch(guide.id)
        manager.auto_project_coplanar_geometry = manager.auto_project_reference_edges = True
        manager.activate_sketch_mode()
        self.assertTrue(manager.selecting_sketch_plane)
        point = graph.latest_solid.faces()[cap].center() + cad.Vector(.8, .4, 0.)
        plotter.renderer.SetWorldPoint(*point, 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._select_sketch_plane()
        self.assertTrue(manager.sketch_editing)
        self.assertIs(manager.parametric_graph, graph)
        active = manager.history_edit_id
        self.assertIsNotNone(active)
        links = manager.history_edit_graph.feature_step(active).parameters['links']
        self.assertEqual([(link['kind'], link['source_id']) for link in links],
                         [('face', stock.id), ('sketch_curve', guide.id)])
        manager.finish_history_sketch()
        full = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 1)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Elliptical cap projections.fcad')
            save_snapshot(snapshot, full.latest_solid, [], [], feature_graph=full)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        guide_step = opened.feature_step(guide.id)
        p, q = guide_step.parameters['entities']
        change_duplicate_only = {**guide_step.parameters, 'entities': [{**p, 'rotation': 240.}, q]}
        opened = opened.replacing(replace(guide_step, parameters=change_duplicate_only))
        self.assertEqual(opened.feature_step(active).parameters['links'], links)
        self.assertEqual({edge.geom_type for _, edge in opened.results[active].linked_edges},
                         {cad.GeomType.ELLIPSE, cad.GeomType.CIRCLE})
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
