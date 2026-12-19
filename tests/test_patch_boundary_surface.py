"""Exact planar Patch from an explicitly picked solid edge loop."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.convex_surface_stitch import stitch_convex_planar_solid
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import convert_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (ANALYTIC_PATCH_BOUNDARY, BOUNDARY_PATCH_KIND, SPATIAL_PATCH_BOUNDARY,
                                   SurfaceBody, boundary_patch_references, patch_boundary_edges,
                                   planar_thicken, spatial_patch_boundary)


def model():
    box = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': ['width', 8., 6.]})
    return FeatureGraph([box], {'width': '10'}), box


def loop_edges(part, z):
    return [i for i, edge in enumerate(part.edges())
            if all(abs(edge.position_at(t).Z - z) < 1.e-7 for t in (0, 1))]


def boundary(graph, z=3.):
    source, refs = boundary_patch_references(graph, loop_edges(graph.latest_solid, z))
    return Feature.create('Boundary Patch', BOUNDARY_PATCH_KIND, {'edges': refs}, source)


def patch_wire(points):
    return list(cad.Wire.make_polygon(points, close=True).edges())


class BoundaryPatchModelTest(unittest.TestCase):
    def test_named_body_topology_exact_curve_copy_resize_save_and_reopen(self):
        graph, box = model()
        solid = graph.latest_solid
        original = _brep(solid)
        feature = boundary(graph)
        self.assertEqual({ref['body_id'] for ref in feature.parameters['edges']}, set(graph.body_names[box.id]))
        self.assertTrue(all(ref['body_frame'] for ref in feature.parameters['edges']))
        built = graph.inserting(1, [feature])
        result = built.results[feature.id]
        self.assertIs(built.latest_solid, solid)
        self.assertEqual(_brep(solid), original)
        self.assertEqual(result.face.geom_type, cad.GeomType.PLANE)
        self.assertFalse(result.face.inner_wires())
        self.assertEqual(len(result.face.edges()), 4)
        self.assertAlmostEqual(result.face.area, 80.)
        self.assertAlmostEqual(result.face.center().Z, 3.)
        self.assertAlmostEqual(result.face.normal_at().Z, 1.)
        self.assertAlmostEqual(planar_thicken(result, 2.).volume, 160.)

        built.set_parameters({'width': '12'})
        self.assertAlmostEqual(built.results[feature.id].face.area, 96.)
        replacement = boundary(built, -3.)
        changed = built.replacing(replace(feature, parameters=replacement.parameters))
        self.assertAlmostEqual(changed.results[feature.id].face.center().Z, -3.)
        self.assertAlmostEqual(changed.results[feature.id].face.normal_at().Z, 1.)
        self.assertAlmostEqual(changed.latest_solid.volume, 576.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'boundary.fcad'
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed,
                          graph_history={'undo': [built.to_data()], 'redo': []})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[feature.id].face.center().Z, -3.)
        self.assertEqual(history['undo'], [built.to_data()])

    def test_rigid_move_keeps_the_same_body_local_edges_and_normal(self):
        graph, box = model()
        move = Feature.create('Place stock', 'move', {'translation': [0., 0., 0.]}, box.id)
        placed = graph.inserting(1, [move])
        feature = boundary(placed)
        built = placed.inserting(2, [feature])
        moved = built.replacing(replace(move, parameters={'translation': [7., 0., 0.],
                                                        'rotation': [90., 0., 0.]}))
        face = moved.results[feature.id].face
        self.assertAlmostEqual(face.area, 80.)
        self.assertAlmostEqual(face.center().X, 7.)
        self.assertAlmostEqual(face.center().Y, -3.)
        self.assertAlmostEqual(face.normal_at().Y, -1.)

    def test_shape_changes_reject_duplicate_and_body_mismatch_without_guessing(self):
        graph, box = model()
        feature = boundary(graph)
        built = graph.inserting(1, [feature])
        refs = feature.parameters['edges']
        solid = graph.latest_solid
        indices = loop_edges(solid, 3.)
        branch = next(i for i, edge in enumerate(solid.edges()) if
                      abs(edge.position_at(0).Z - edge.position_at(1).Z) > 1.e-7)
        _source, branch_refs = boundary_patch_references(graph, [*indices, branch])
        with self.assertRaisesRegex(ValueError, 'open end or branch'):
            built.replacing(replace(feature, parameters={'edges': branch_refs}))
        with self.assertRaisesRegex(ValueError, 'same edge twice'):
            built.replacing(replace(feature, parameters={'edges': refs[:3] + refs[:1]}))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(feature, parameters={'edges': [{**ref, 'body_id': 'other'} for ref in refs]}))
        with self.assertRaisesRegex(ValueError, 'topology changed'):
            built.replacing(replace(box, parameters={'type': 'cylinder', 'dimensions': [5., 6.]}))

    def test_native_ellipse_and_line_arc_loop_keep_exact_curves(self):
        ellipse = cad.Edge.make_ellipse(4., 2., plane=cad.Plane(origin=(5., 1., 7.)))
        result = patch_boundary_edges([ellipse.reversed()], curved=True).face
        self.assertAlmostEqual(result.area, 8. * math.pi, places=6)
        self.assertAlmostEqual(result.normal_at().Z, 1.)
        self.assertEqual([edge.geom_type for edge in result.edges()], [cad.GeomType.ELLIPSE])

        arc = cad.Edge.make_circle(3., start_angle=0., end_angle=180.)
        line = cad.Edge.make_line(arc.position_at(1), arc.position_at(0))
        wire = cad.Wire([arc, line])
        half = patch_boundary_edges(list(wire.edges()), curved=True).face
        self.assertAlmostEqual(half.area, 4.5 * math.pi, places=6)
        self.assertEqual({edge.geom_type for edge in half.edges()}, {cad.GeomType.LINE, cad.GeomType.CIRCLE})
        with self.assertRaisesRegex(ValueError, 'open end or branch'):
            patch_boundary_edges([arc], curved=True)
        with self.assertRaisesRegex(ValueError, 'connected loop'):
            patch_boundary_edges([ellipse, *wire.edges()], curved=True)

    def test_round_solid_rim_round_trips_v187_and_does_not_mutate_source(self):
        cylinder = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': ['r', 6.]})
        base = FeatureGraph([cylinder], {'r': 3.})
        solid = base.latest_solid
        original = _brep(solid)
        rim = max((i for i, edge in enumerate(solid.edges()) if edge.geom_type == cad.GeomType.CIRCLE),
                  key=lambda i: solid.edges()[i].arc_center.Z)
        source, refs = boundary_patch_references(base, [rim], curved=True)
        surface = Feature.create('Rim Patch', BOUNDARY_PATCH_KIND,
                                 {'edges': refs, ANALYTIC_PATCH_BOUNDARY: True}, source)
        graph = base.inserting(1, [surface])
        self.assertIs(graph.latest_solid, solid)
        self.assertEqual(_brep(solid), original)
        self.assertAlmostEqual(graph.results[surface.id].face.area, 9. * math.pi, places=6)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'round-boundary.fcad'
            save_snapshot(path, solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 187)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertAlmostEqual(restored.results[surface.id].face.area, 9. * math.pi, places=6)
        restored.set_parameters({'r': 4.})
        self.assertAlmostEqual(restored.results[surface.id].face.area, 16. * math.pi, places=6)

    def test_spatial_boundary_exact_bilinear_and_no_fold(self):
        points = [(0., 0., 0.), (4., 0., 0.), (4., 4., 0.), (0., 4., 2.)]
        edges = patch_wire(points)
        expected = cad.Vector(2., 2., .5)
        for selected in (edges, list(reversed(edges))):
            face = spatial_patch_boundary(selected).face
            self.assertEqual(len(face.outer_wire().edges()), 4)
            self.assertLess((face.position_at(.5, .5) - expected).length, 1.e-7)
            self.assertGreater(face.normal_at(.5, .5).Z, 0)
        with self.assertRaisesRegex(ValueError, 'planar'):
            spatial_patch_boundary(patch_wire([(0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0)]))
        with self.assertRaisesRegex(ValueError, 'strictly convex'):
            spatial_patch_boundary(patch_wire([(0, 0, 0), (4, 4, 0), (4, 0, 0), (0, 4, .1)]))

    def test_skew_tetrahedron_edge_loop_reopens_at_v188_without_solid_change(self):
        a, b, c, d = (0., 0., 0.), (4., 0., 0.), (4., 4., 0.), (0., 4., 2.)
        triangles = [SurfaceBody(cad.Face(cad.Wire.make_polygon(vertices, close=True)))
                     for vertices in ((a, b, c), (a, b, d), (a, c, d), (b, c, d))]
        solid = stitch_convex_planar_solid(triangles)
        base = convert_snapshot(solid, [], [], [])
        original = _brep(base.latest_solid)
        wanted = {frozenset(pair) for pair in ((a, b), (b, c), (c, d), (d, a))}
        indices = [i for i, edge in enumerate(base.latest_solid.edges())
                   if frozenset(tuple(vertex.center()) for vertex in edge.vertices()) in wanted]
        self.assertEqual(len(indices), 4)
        source, refs = boundary_patch_references(base, indices)
        step = Feature.create('Spatial Boundary', BOUNDARY_PATCH_KIND,
                              {'edges': refs, SPATIAL_PATCH_BOUNDARY: True}, source)
        graph = base.inserting(len(base.features), [step])
        self.assertEqual(_brep(graph.latest_solid), original)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'spatial-patch.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 188)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertLess((restored.results[step.id].face.position_at(.5, .5)
                         - cad.Vector(2., 2., .5)).length, 1.e-7)

    def test_open_disconnected_nonplanar_and_crossed_rejected_without_repair(self):
        l_shape = [(0, 0, 0), (4, 0, 0), (4, 2, 0), (2, 2, 0), (2, 4, 0), (0, 4, 0)]
        loop = patch_wire(l_shape)
        self.assertAlmostEqual(patch_boundary_edges(list(reversed(loop))).face.area, 12.)
        self.assertAlmostEqual(patch_boundary_edges(loop).face.normal_at().Z, 1.)
        with self.assertRaisesRegex(ValueError, 'open end or branch'):
            patch_boundary_edges(loop[:-1])
        with self.assertRaisesRegex(ValueError, 'connected loop'):
            patch_boundary_edges(loop + patch_wire([(6, 6, 0), (8, 6, 0), (8, 8, 0)]))
        with self.assertRaisesRegex(ValueError, 'coplanar'):
            patch_boundary_edges(patch_wire([(0, 0, 0), (4, 0, 0), (4, 4, 1), (0, 4, 0)]))
        with self.assertRaisesRegex(ValueError, 'invalid|intersecting'):
            patch_boundary_edges(patch_wire([(0, 0, 0), (4, 2, 0), (4, 0, 0), (0, 3, 0)]))
        independent = [cad.Edge.make_line(a, b) for a, b in zip(l_shape, l_shape[1:] + l_shape[:1])]
        with self.assertRaisesRegex(ValueError, 'open end or branch'):
            patch_boundary_edges(independent)


class BoundaryPatchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_mouse_select_edges_command_and_browser_replace_undo(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        graph, _box = model()
        manager.install_parametric_graph(graph)
        browser.refresh(manager)
        manager.scene_priority = 'edge'

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        plotter.show(auto_close=False)
        camera = plotter.camera
        camera.SetFocalPoint(0., 0., 0.)
        camera.SetViewUp(0., 1., 0.)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(7.)
        renderer = plotter.renderer
        interactor = plotter.iren.interactor

        def pick_loop(z):
            camera.SetPosition(0., 0., 20. if z > 0. else -20.)
            plotter.reset_camera_clipping_range()
            plotter.render()
            for i, (x, y) in enumerate(((4.96, 0.), (0., 3.96), (-4.96, 0.), (0., -3.96))):
                renderer.SetWorldPoint(x, y, z, 1.)
                renderer.WorldToDisplay()
                interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
                interactor.SetShiftKey(i > 0)
                try:
                    manager._on_click()
                finally:
                    interactor.SetShiftKey(False)
            self.assertEqual(manager.selected_edge_indices, set(loop_edges(manager.current_part, z)))

        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('patch_boundary', 'Patch Boundary Edges', owner.open_boundary_patch)])
        command = owner.command_actions['patch_boundary']
        command.trigger()
        self.assertIn('Select the edges of one closed planar boundary', owner.report_status.call_args.args[0])
        pick_loop(3.)
        body_actor = plotter.actors['main_part']
        command.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, BOUNDARY_PATCH_KIND)
        self.assertIs(plotter.actors['main_part'], body_actor)
        self.assertIn(feature.id, scene.actors)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, scene.actors)
        pick_loop(-3.)
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        edit = next(action for action in context.actions() if action.text() == 'Replace Patch Boundary from Selected Edges')
        try:
            edit.trigger()
            result = manager.parametric_graph.results[feature.id]
            self.assertAlmostEqual(result.face.center().Z, -3.)
            self.assertIs(plotter.actors['main_part'], body_actor)
            pick_loop(3.)
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.center().Z, 3.)
            self.assertTrue(manager.undo_solid())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.center().Z, -3.)
        finally:
            context.deleteLater()
