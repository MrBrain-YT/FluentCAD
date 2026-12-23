"""Exact selected outer/inner solid-edge loops for planar Patch."""

from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt

from UI.model.feature_graph import Feature
from UI.model.planar_patch_loops import (
    PLANAR_PATCH_LOOPS, PLANAR_PATCH_LOOPS_ARCHIVE, patch_with_native_holes, selected_patch_components,
)
from UI.model.legacy_conversion import convert_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND, boundary_patch_references, planar_thicken
from test_planar_patch_surface import _brep
from test_planar_spline_patch import bowed_wire, integrated_area
from test_sheet_base_flange import archive_version


def rectangle(x=0., y=0., w=14., h=10., z=0.):
    return cad.Wire.make_polygon([(x, y, z), (x + w, y, z), (x + w, y + h, z), (x, y + h, z)],
                                 close=True)


def circle(x=4., y=4., r=2., z=0.):
    return cad.Edge.make_circle(r, plane=cad.Plane(origin=(x, y, z)))


def elliptical(x=10., y=6., z=0.):
    return cad.Edge.make_ellipse(1.6, .8, plane=cad.Plane(origin=(x, y, z)))


def shell_stock():
    source = cad.Face(rectangle(), [cad.Wire([circle()]), cad.Wire([elliptical()])])
    base = convert_snapshot(cad.extrude(source, amount=3.), [], [], [])
    top = max(base.latest_solid.faces(), key=lambda face: face.center().Z)
    indices = [i for i, edge in enumerate(base.latest_solid.edges())
               if any(edge.is_same(other) for other in top.edges())]
    return base, indices


def build_step(base, indices):
    source_id, refs = boundary_patch_references(base, indices, curved=True)
    return Feature.create('Patch rim with holes', BOUNDARY_PATCH_KIND,
                          {'edges': refs, PLANAR_PATCH_LOOPS: True}, source_id)


class PlanarPatchLoopsTest(unittest.TestCase):
    def test_circular_and_elliptical_holes_preserve_exact_area_curves_and_volume(self):
        exterior = list(rectangle().edges())
        hole_circle, hole_ellipse = circle(), elliptical()
        selection = [hole_ellipse.reversed(), exterior[2], exterior[0].reversed(),
                     hole_circle, exterior[3], exterior[1]]
        source = cad.Compound(selection)
        before = _brep(source)
        surface = patch_with_native_holes(selection)
        self.assertTrue(surface.face.is_valid)
        self.assertEqual(len(surface.face.inner_wires()), 2)
        self.assertEqual(sorted(len(loop.edges()) for loop in surface.face.inner_wires()), [1, 1])
        self.assertEqual({loop.edges()[0].geom_type for loop in surface.face.inner_wires()},
                         {cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE})
        expected = 140. - math.pi * (4. + 1.6 * .8)
        self.assertAlmostEqual(integrated_area(surface.face), expected, places=7)
        self.assertAlmostEqual(planar_thicken(surface, 2.).volume, expected * 2., places=6)
        for point, state in (((4., 4., 0.), TopAbs_OUT), ((10., 6., 0.), TopAbs_OUT),
                             ((1., 1., 0.), TopAbs_IN), ((7., 5., 0.), TopAbs_IN)):
            classified = BRepClass_FaceClassifier(surface.face.wrapped, gp_Pnt(*point), 1.e-7)
            self.assertEqual(classified.State(), state)
        self.assertEqual(_brep(source), before)

    def test_bowed_spline_outer_with_polygon_hole_keeps_shape_under_rotated_body_frame(self):
        exterior = bowed_wire()
        bore = rectangle(2., 1., 4., 2.)
        pose = cad.Location((30., -6., 8.), (45., 20., -75.))
        edges = [*exterior.moved(pose).edges(), *bore.moved(pose).edges()]
        face = patch_with_native_holes(reversed(edges), body_location=pose).face
        self.assertAlmostEqual(integrated_area(face), 46., places=6)
        self.assertEqual(len(face.edges()), 8)
        self.assertEqual(sum(edge.geom_type == cad.GeomType.BEZIER for edge in face.edges()), 1)
        normal = cad.Vertex(0., 0., 1.).moved(pose).center() - cad.Vertex(0., 0., 0.).moved(pose).center()
        self.assertGreater(normal.dot(face.normal_at()), .999999)

    def test_circular_exterior_and_spline_interior_become_a_single_native_face(self):
        outer = circle(5., 3., 12.)
        hole = bowed_wire()
        face = patch_with_native_holes([outer, *hole.edges()]).face
        self.assertAlmostEqual(integrated_area(face), math.pi * 144. - 54., places=6)
        self.assertEqual(len(face.outer_wire().edges()), 1)
        self.assertEqual(len(face.inner_wires()), 1)
        self.assertTrue(any(edge.geom_type == cad.GeomType.BEZIER for edge in face.inner_wires()[0].edges()))

    def test_distinct_closed_components_do_not_join_geometrically_touching_edges(self):
        outer = list(rectangle().edges())
        tangent = circle(x=2., y=4.)
        self.assertEqual({len(group) for group in selected_patch_components([*outer, tangent])}, {1, 4})
        with self.assertRaisesRegex(ValueError, 'touch or intersect'):
            patch_with_native_holes([*outer, tangent])
        with self.assertRaisesRegex(ValueError, 'same edge twice'):
            selected_patch_components([*outer, outer[0].reversed()])

    def test_disconnected_nested_crossed_nonplanar_and_open_loops_all_fail_closed(self):
        outer = list(rectangle().edges())
        cases = (
            ([*outer, circle(x=19., y=4.)], 'exterior'),
            ([*outer, circle(), circle(r=.4)], 'cannot contain'),
            ([*outer, circle(), circle(x=6., y=4.)], 'touch or intersect'),
            ([*outer, circle(z=.01)], 'one native plane'),
            ([*outer, *list(rectangle(8., 2., 2., 2.).edges())[:2]], 'open end or branch'),
        )
        for selection, error in cases:
            with self.subTest(error=error):
                original = cad.Compound(selection)
                before = _brep(original)
                with self.assertRaisesRegex(ValueError, error):
                    patch_with_native_holes(selection)
                self.assertEqual(_brep(original), before)
        with self.assertRaisesRegex(ValueError, 'one to eight'):
            patch_with_native_holes([*outer, *(circle(x=i, y=5., r=.1) for i in range(1, 10))])

    def test_feature_refs_follow_rigid_source_on_read_and_keep_selected_holes(self):
        base, indices = shell_stock()
        self.assertEqual(len(indices), 6)
        origin = Feature.create('Place stock', 'move', {'translation': [0., 0., 0.]}, base.latest_solid_id)
        placed = base.inserting(len(base.features), [origin])
        step = build_step(placed, indices)
        with_patch = placed.inserting(len(placed.features), [step])
        self.assertIs(with_patch.latest_solid, placed.latest_solid)
        original = integrated_area(with_patch.results[step.id].face)
        changed = with_patch.replacing(replace(origin, parameters={'translation': [2., -1., 5.],
                                                                   'rotation': [0., 0., 35.]}))
        face = changed.results[step.id].face
        self.assertAlmostEqual(integrated_area(face), original, places=7)
        self.assertAlmostEqual(face.center().Z, 8., places=6)
        self.assertEqual(len(face.inner_wires()), 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'edge-rim-holes.fcad'
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed,
                          graph_history={'undo': [with_patch.to_data()], 'redo': []})
            self.assertEqual(archive_version(path), PLANAR_PATCH_LOOPS_ARCHIVE)
            *_, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(reopened.to_data(), changed.to_data())
            self.assertEqual(history['undo'], [with_patch.to_data()])
            self.assertEqual(len(reopened.results[step.id].face.inner_wires()), 2)
        without_holes = step.parameters['edges'][:-2]
        with self.assertRaises(ValueError):
            changed.replacing(replace(step, parameters={'edges': without_holes, PLANAR_PATCH_LOOPS: True}))

    def test_existing_patch_boundary_command_commits_multi_loop_once_and_undoes(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        base, indices = shell_stock()
        original_volume = base.latest_solid.volume
        manager.install_parametric_graph(base, reset_history=True)
        manager.selected_edge_indices = set(indices)
        self.assertTrue(owner.open_boundary_patch(), owner.report_status.call_args_list)
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[PLANAR_PATCH_LOOPS])
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 2)
        self.assertIs(manager.current_part, base.latest_solid)
        self.assertAlmostEqual(manager.current_part.volume, original_volume, places=7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), base.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertIn(step.id, manager.parametric_graph.results)
