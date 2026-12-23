"""A native single-span triangular patch with an exact three-sided UV trim."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt2d

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import convert_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND, boundary_patch_references
from UI.model.triangular_patch import TRIANGULAR_PATCH_ARCHIVE, TRIANGULAR_PATCH_BOUNDARY, triangular_spatial_patch
from test_planar_spline_patch import bezier, integrated_area
from test_sheet_base_flange import archive_version


def outline():
    a, b, c = (0., 0., 0.), (9., 0., 0.), (0., 9., 0.)
    return cad.Wire([bezier((a, (3., 0., 1.), (6., 0., 2.), b)),
                     cad.Edge.make_line(b, c), cad.Edge.make_line(c, a)])


def stock():
    surface = triangular_spatial_patch(list(outline().edges())).face
    solid = cad.Solid.extrude(surface, (0., 0., -4.))
    base = convert_snapshot(solid, [], [], [])
    cap = max(base.latest_solid.faces(), key=lambda face: face.center().Z)
    indices = [i for i, edge in enumerate(base.latest_solid.edges())
               if any(edge.is_same(other) for other in cap.edges())]
    return base, indices


class TriangularSpatialPatchTest(unittest.TestCase):
    def assert_boundary(self, sources, face):
        self.assertTrue(face.is_valid)
        self.assertFalse(face.inner_wires())
        self.assertTrue(face.outer_wire().is_closed)
        self.assertEqual(len(face.edges()), 3)
        for source in sources:
            self.assertEqual(sum(all(edge.distance_to(cad.Vertex(*source.position_at(t))) < 1.e-7
                                     for t in (0., .1, .32, .57, .72, .88, 1.))
                                 for edge in face.edges()), 1)

    def test_known_polynomial_triangle_has_no_fourth_edge_or_untrimmed_uv_corner(self):
        edges = list(outline().edges())
        face = triangular_spatial_patch(edges).face
        self.assert_boundary(edges, face)
        support = BRep_Tool.Surface_s(face.wrapped)
        for u, v in ((.12, .1), (.21, .4), (.75, .2), (.03, .9), (.25, .25)):
            a = 1. - u - v
            expected = 3. * a*a*u + 6. * a*u*u
            point = support.Value(u, v)
            self.assertAlmostEqual(point.X(), 9.*u, places=7)
            self.assertAlmostEqual(point.Y(), 9.*v, places=7)
            self.assertAlmostEqual(point.Z(), expected, places=7)
            self.assertEqual(BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(u,v),1.e-7).State(), TopAbs_IN)
        self.assertEqual(BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(.8,.8),1.e-7).State(), TopAbs_OUT)
        self.assertGreater(integrated_area(face), 40.5)

    def test_reordered_reversed_and_rotated_triangle_keeps_finite_native_loci(self):
        wire = outline()
        expected = triangular_spatial_patch(list(wire.edges())).face
        pose = cad.Location((3., 7., -6.), (-45., 17., 38.))
        edges = [edge.reversed() for edge in reversed(list(wire.moved(pose).edges()))]
        changed = triangular_spatial_patch(edges, body_location=pose).face
        self.assert_boundary(edges, changed)
        self.assertAlmostEqual(integrated_area(changed), integrated_area(expected), places=6)
        z = cad.Vertex(0,0,1).moved(pose).center() - cad.Vertex(0,0,0).moved(pose).center()
        self.assertGreater(changed.normal_at(.25,.25).dot(z), .9)

    def test_off_axis_or_irrational_rim_fails_without_simplifying_the_shape(self):
        a,b,c=(0.,0.,0.),(9.,0.,0.),(0.,9.,0.)
        right = cad.Edge.make_line(b,c)
        left = cad.Edge.make_line(c,a)
        offside = bezier((a,(3.,1.,1.),(6.,0.,2.),b))
        with self.assertRaisesRegex(ValueError,'project affinely'):
            triangular_spatial_patch(list(cad.Wire([offside,right,left]).edges()))
        wrong = bezier((a,(3.,0.,1.),(6.,0.,2.),b),(1.,3.,2.,1.))
        with self.assertRaisesRegex(ValueError,'nonrational'):
            triangular_spatial_patch(list(cad.Wire([wrong,right,left]).edges()))
        planar = bezier((a,(3.,0.,0.),(6.,0.,0.),b))
        with self.assertRaisesRegex(ValueError,'boundary is planar'):
            triangular_spatial_patch(list(cad.Wire([planar,right,left]).edges()))

    def test_timeline_graph_preserves_body_local_triangle_after_rigid_move(self):
        base, indices = stock()
        self.assertEqual(len(indices), 3)
        move = Feature.create('Move', 'move', {'translation':[0.,0.,0.]}, base.latest_solid_id)
        placed = base.inserting(len(base.features),[move])
        source, refs = boundary_patch_references(placed, indices)
        patch = Feature.create('Triangular Patch',BOUNDARY_PATCH_KIND,
                               {'edges':refs,TRIANGULAR_PATCH_BOUNDARY:True},source)
        built = placed.inserting(len(placed.features),[patch])
        self.assertIs(built.latest_solid,placed.latest_solid)
        previous = built.results[patch.id].face
        shifted = built.replacing(replace(move,parameters={'translation':[3.,5.,7.]}))
        changed = shifted.results[patch.id].face
        self.assertAlmostEqual(integrated_area(previous),integrated_area(changed),places=6)
        self.assertLess((changed.center()-previous.center()-cad.Vector(3.,5.,7.)).length,1.e-6)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'triangular.fcad'
            save_snapshot(path,shifted.latest_solid,[],[],feature_graph=shifted)
            self.assertEqual(archive_version(path),TRIANGULAR_PATCH_ARCHIVE)
            *_, restored = load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),shifted.to_data())
            self.assertEqual(len(restored.results[patch.id].face.edges()),3)

    def test_spatial_patch_viewport_action_accepts_three_actual_edges_and_supports_undo(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        base,indices=stock()
        manager.install_parametric_graph(base,reset_history=True)
        manager.selected_edge_indices=set(indices)
        self.assertTrue(owner.open_spatial_boundary_patch(),owner.report_status.call_args_list)
        operation=manager.parametric_graph.features[-1]
        self.assertTrue(operation.parameters[TRIANGULAR_PATCH_BOUNDARY])
        self.assertEqual(len(manager.parametric_graph.results[operation.id].face.edges()),3)
        self.assertIs(manager.current_part,base.latest_solid)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(operation.id,manager.parametric_graph.results)
