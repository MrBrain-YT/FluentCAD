"""Exact trimmed OCC isocurves and temporary native inspection overlays."""
import math
import unittest

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cone, gp_Cylinder, gp_Dir, gp_Pln, gp_Pnt, gp_Sphere, gp_Torus
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from test_rendered_measure import RenderedMeasureTest as _MeasureFixture
from test_cylindrical_surface_offset import step_from_stock, stock
from UI.main.isocurve_dialog import ISOCURVE_ACTORS
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.cad_curvature import edge_comb
from UI.model.multi_view_scene import MultiViewScene
from UI.model.surface_isocurves import face_isocurves


class IsocurveModelTest(unittest.TestCase):
    def test_plane_isos_use_native_u_v_and_clip_against_rotated_entire_rectangle(self):
        rectangle = cad.Face.make_rect(10., 6.)
        outer = rectangle.outer_wire().rotate(cad.Axis.Z, 34.)
        xy = gp_Pln(gp_Pnt(0., 0., 0.), gp_Dir(0., 0., 1.))
        planar = cad.Face(BRepBuilderAPI_MakeFace(xy, outer.wrapped, True).Face())
        # Rotate the BRep location in 3D too, independently of its UV trim.
        face = planar.moved(cad.Location((8., 3., -6.), (15., 50., -28.)))
        before = _brep(face)
        actual = face_isocurves(face, 5, 5)
        self.assertEqual([len(actual.constant_u), len(actual.constant_v)], [5, 5])
        for direction in (actual.constant_u, actual.constant_v):
            lengths = [edge.length for edge in direction]
            self.assertGreater(max(lengths) - min(lengths), 2.)  # not a projected UV bounding box
            for edge in direction:
                self.assertEqual(edge.geom_type, cad.GeomType.LINE)
                self.assertLess(face.outer_wire().distance_to(cad.Vertex(*edge.position_at(0.))), 1.e-7)
                self.assertLess(face.outer_wire().distance_to(cad.Vertex(*edge.position_at(1.))), 1.e-7)
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(.5))), 1.e-7)
                self.assertGreater(face.outer_wire().distance_to(cad.Vertex(*edge.position_at(.5))), .1)
                self.assertTrue(all(t.magnitude_per_mm == 0. for t in edge_comb(edge, 8)))
        self.assertEqual(_brep(face), before)
        self.assertEqual(face_isocurves(face, 0, 0).constant_u, ())

    def test_planar_isocurves_clip_at_holes_on_moved_and_reversed_face(self):
        outer = cad.Face.make_rect(10., 10.).outer_wire()
        raw = cad.Face(outer, [cad.Wire.make_circle(3.)])
        moved = raw.moved(cad.Location((4., -3., 1.), (12., 22., 1.)))
        for face in (moved, -moved):
            before = _brep(face)
            curves = face_isocurves(face, 1, 1)
            for family in (curves.constant_u, curves.constant_v):
                self.assertEqual(len(family), 2)
                for edge in family:
                    self.assertAlmostEqual(edge.length, 2., places=6)
                    for t in (0., .3, .7, 1.):
                        self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)
            self.assertEqual(_brep(face), before)

    def test_planar_isocurves_split_across_a_concave_open_notch(self):
        wire = cad.Wire.make_polygon([(-5., -4.), (5., -4.), (5., 4.), (2., 4.),
                                      (2., -2.), (-2., -2.), (-2., 4.), (-5., 4.)], close=True)
        xy = gp_Pln(gp_Pnt(0., 0., 0.), gp_Dir(0., 0., 1.))
        face = cad.Face(BRepBuilderAPI_MakeFace(xy, wire.wrapped, True).Face())
        curves = face_isocurves(face, 1, 1)
        self.assertEqual(len(curves.constant_u), 1)
        self.assertAlmostEqual(curves.constant_u[0].length, 2.)
        self.assertEqual(len(curves.constant_v), 2)
        for edge in curves.constant_v:
            self.assertAlmostEqual(edge.length, 3.)
            self.assertGreater(abs(edge.position_at(.5).X), 2.)

    def test_full_native_cylinder_u_lines_v_circles_curvature_axis_and_finite_rims(self):
        frame = gp_Ax3(gp_Pnt(4., 2., 3.), gp_Dir(2., 1., -3.), gp_Dir(1., -2., 0.))
        support = gp_Cylinder(frame, 5.)
        native = cad.Face(BRepBuilderAPI_MakeFace(support, 0., math.tau, -2., 8.).Face())
        axis = cad.Vector(frame.Direction().Coord())
        origin = cad.Vector(frame.Location().Coord())
        for face in (native, -native):
            before = _brep(face)
            result = face_isocurves(face, 3, 4)
            self.assertEqual(result.radius_mm, 5.)
            for edge in result.constant_u:
                self.assertEqual(edge.geom_type, cad.GeomType.LINE)
                self.assertAlmostEqual(edge.length, 10.)
                self.assertEqual(sorted(round((edge.position_at(t) - origin).dot(axis), 9) for t in (0., 1.)),
                                 [-2., 8.])
                self.assertAlmostEqual(abs(edge.tangent_at(.5).dot(axis)), 1.)
                self.assertTrue(all(t.magnitude_per_mm == 0. for t in edge_comb(edge, 8)))
            for edge, height in zip(result.constant_v, (0., 2., 4., 6.)):
                self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                self.assertTrue(edge.is_closed)
                self.assertAlmostEqual(edge.length, math.tau * 5.)
                center = origin + axis * height
                for tooth in edge_comb(edge, 20):
                    radial = cad.Vector(tooth.point_mm) - center
                    self.assertAlmostEqual(radial.dot(axis), 0.)
                    self.assertAlmostEqual(radial.length, 5.)
                    self.assertAlmostEqual(tooth.magnitude_per_mm, .2)
                    self.assertAlmostEqual(cad.Vector(tooth.vector_per_mm).dot(radial), -1.)
            self.assertEqual(_brep(face), before)
        sector = cad.Face(BRepBuilderAPI_MakeFace(support, 5.6, 6.85, -2., 8.).Face())
        before = _brep(sector)
        grids = face_isocurves(sector, 2, 2)
        for edge in grids.constant_u:
            self.assertEqual(edge.geom_type, cad.GeomType.LINE)
            self.assertAlmostEqual(edge.length, 10.)
        for edge in grids.constant_v:
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.length, 6.25)
            self.assertTrue(all(abs(t.magnitude_per_mm - .2) < 1.e-8 for t in edge_comb(edge, 8)))
        for edge in (*grids.constant_u, *grids.constant_v):
            for t in (0., 1.):
                self.assertLess(sector.outer_wire().distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)
        self.assertEqual(_brep(sector), before)
        vertical = next(f for f in cad.Cylinder(5., 6.).faces() if f.geom_type == cad.GeomType.CYLINDER)
        pierced = vertical.cut(cad.Box(3., 2., 2.).moved(cad.Pos(0., 4.8, 0.)))
        clipped = face_isocurves(pierced, 1, 1)
        self.assertEqual(len(clipped.constant_u), 1)
        self.assertEqual(len(clipped.constant_v), 1)
        self.assertFalse(clipped.constant_v[0].is_closed)
        self.assertAlmostEqual(clipped.constant_v[0].length, 5.*(math.tau-2.*math.asin(1.5/5.)), places=6)
        for t in (0., .2, .5, .8, 1.):
            self.assertLess(pierced.distance_to(cad.Vertex(*clipped.constant_v[0].position_at(t))), 1.e-6)
        for count in (-1, True, 17):
            with self.assertRaisesRegex(ValueError, '0–16'):
                face_isocurves(native, count, 2)


    def test_exact_conical_circles_and_trimmed_arcs_have_variable_radius_and_comb(self):
        frame = gp_Ax3(gp_Pnt(2., 4., 8.), gp_Dir(1., 0., 2.), gp_Dir(0., 1., 0.))
        tilt = math.radians(25.)
        cone = gp_Cone(frame, tilt, 4.)
        for final in (math.tau, 1.7):
            with self.subTest(final=final):
                face = cad.Face(BRepBuilderAPI_MakeFace(cone, 0., final, 0., 8.).Face())
                before = _brep(face)
                native = face_isocurves(face, 3, 3)
                self.assertIsNone(native.radius_mm)
                for edge in native.constant_u:
                    self.assertEqual(edge.geom_type, cad.GeomType.LINE)
                    self.assertAlmostEqual(edge.length, 8.)
                    self.assertTrue(all(tooth.magnitude_per_mm == 0. for tooth in edge_comb(edge, 8)))
                for edge, v, radius in zip(native.constant_v, (2., 4., 6.), native.circular_radii_mm, strict=True):
                    self.assertEqual(edge.is_closed, final == math.tau)
                    self.assertAlmostEqual(radius, 4. + v * math.sin(tilt))
                    self.assertAlmostEqual(edge.length, radius * final)
                    self.assertTrue(all(abs(tooth.magnitude_per_mm - 1. / radius) < 1.e-8
                                        for tooth in edge_comb(edge, 8)))
                    for fraction in (0., .37, .91, 1.):
                        self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(fraction))), 1.e-7)
                self.assertEqual(_brep(face), before)


    def test_full_sphere_uses_native_meridians_and_latitudes_with_distinct_curvatures(self):
        frame = gp_Ax3(gp_Pnt(2., 4., 8.), gp_Dir(1., 0., 2.), gp_Dir(0., 1., 0.))
        radius = 6.
        sphere = gp_Sphere(frame, radius)
        face = cad.Face(BRepBuilderAPI_MakeFace(sphere, 0., math.tau, -math.pi / 2., math.pi / 2.).Face())
        moved = face.moved(cad.Location((12., -5., 3.), (4., -30., 10.)))
        before = _brep(moved)
        native = face_isocurves(moved, 3, 3)
        self.assertEqual((len(native.constant_u), len(native.constant_v), len(native.circular_edges)), (3, 3, 6))
        for edge in native.constant_u:
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.length, math.pi * radius)
            self.assertAlmostEqual(edge.radius, radius)
        for edge, latitude in zip(native.constant_v, (-math.pi / 4., 0., math.pi / 4.), strict=True):
            self.assertTrue(edge.is_closed)
            self.assertAlmostEqual(edge.radius, radius * math.cos(latitude))
        for edge in native.circular_edges:
            for t in (0., .13, .55, .97, 1.):
                self.assertLess(moved.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)
            for tooth in edge_comb(edge, 8):
                self.assertAlmostEqual(tooth.magnitude_per_mm, 1. / edge.radius)
        self.assertEqual(_brep(moved), before)
        cap = cad.Face(BRepBuilderAPI_MakeFace(sphere, 0., math.tau, 0., math.pi / 2.).Face())
        clipped = face_isocurves(cap, 3, 3)
        self.assertEqual((len(clipped.constant_u), len(clipped.constant_v)), (3, 3))
        for edge in clipped.constant_u:
            self.assertAlmostEqual(edge.length, math.pi * radius / 2.)
        for edge, latitude in zip(clipped.constant_v, (math.pi/8., math.pi/4., 3.*math.pi/8.), strict=True):
            self.assertTrue(edge.is_closed)
            self.assertAlmostEqual(edge.radius, radius*math.cos(latitude))

    def test_regular_sphere_patch_has_exact_open_meridians_and_latitudes(self):
        frame = gp_Ax3(gp_Pnt(2., 4., 8.), gp_Dir(1., 0., 2.), gp_Dir(0., 1., 0.))
        radius = 6.
        u0, u1, v0, v1 = .25, 2.4, -.7, .5
        sphere = gp_Sphere(frame, radius)
        patch = cad.Face(BRepBuilderAPI_MakeFace(sphere, u0, u1, v0, v1).Face())
        patch = patch.moved(cad.Location((3., -2., 6.), (12., -8., 9.)))
        before = _brep(patch)
        curves = face_isocurves(patch, 3, 2)
        for edge in curves.constant_u:
            self.assertAlmostEqual(edge.radius, radius)
            self.assertAlmostEqual(edge.length, radius * (v1 - v0))
        for edge, latitude in zip(curves.constant_v, (-.3, .1), strict=True):
            expected_radius = radius * math.cos(latitude)
            self.assertAlmostEqual(edge.radius, expected_radius)
            self.assertAlmostEqual(edge.length, expected_radius * (u1 - u0))
        for edge in curves.circular_edges:
            self.assertFalse(edge.is_closed)
            for t in (0., 1.):
                self.assertLess(patch.outer_wire().distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)
            for tooth in edge_comb(edge, 8):
                self.assertAlmostEqual(tooth.magnitude_per_mm, 1. / edge.radius)
        self.assertEqual(_brep(patch), before)

    def test_regular_torus_patch_and_one_period_bands_respect_both_trims(self):
        frame = gp_Ax3(gp_Pnt(2., 4., 8.), gp_Dir(1., 0., 2.), gp_Dir(0., 1., 0.))
        torus = gp_Torus(frame, 9., 2.)
        for u1, v1 in ((1.8, 2.4), (math.tau, 2.4), (1.8, math.tau)):
            with self.subTest(u1=u1, v1=v1):
                face = cad.Face(BRepBuilderAPI_MakeFace(torus, 0., u1, 0., v1).Face())
                face = -face.moved(cad.Location((3., -2., 6.), (12., -8., 9.)))
                before = _brep(face)
                curves = face_isocurves(face, 2, 2)
                for edge in curves.constant_u:
                    self.assertEqual(edge.is_closed, v1 == math.tau)
                    self.assertAlmostEqual(edge.length, 2. * v1, places=6)
                for i, edge in enumerate(curves.constant_v, 1):
                    self.assertEqual(edge.is_closed, u1 == math.tau)
                    self.assertAlmostEqual(edge.length, (9. + 2. * math.cos(i * v1 / 3.)) * u1, places=6)
                for edge in curves.circular_edges:
                    for t in (0., .35, .9, 1.):
                        self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)
                self.assertEqual(_brep(face), before)

    def test_closed_torus_supplies_two_native_circular_families_without_changing_geometry(self):
        frame = cad.Plane((7., -3., 11.), x_dir=(1., 0., 0.), z_dir=(0., 2., 1.))
        torus = cad.Solid.make_torus(9., 2., frame)
        face, = torus.faces()
        before = _brep(face)
        curves = face_isocurves(face, 3, 4)
        self.assertEqual(len(curves.constant_u), 3)
        self.assertEqual(len(curves.constant_v), 4)
        self.assertEqual(len(curves.circular_edges), 7)
        for edge in curves.constant_u:
            self.assertAlmostEqual(edge.radius, 2.)
            self.assertTrue(all(abs(tooth.magnitude_per_mm - .5) < 1.e-8 for tooth in edge_comb(edge, 8)))
        for edge in curves.constant_v:
            self.assertTrue(7. <= edge.radius <= 11.)
        for edge in curves.circular_edges:
            self.assertTrue(edge.is_closed)
            for t in (0., .13, .55, .97):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)
        self.assertEqual(_brep(face), before)


class IsocurveViewportTest(unittest.TestCase):
    def setUp(self):
        _MeasureFixture.setUpClass()
        fixture = self.fixture = _MeasureFixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        self.layout, self.manager, self.plotter = fixture.layout, fixture.manager, fixture.native
        self.plotter.show(auto_close=False)

    def test_command_real_solid_face_renders_trimmed_colored_lines_and_esc_restores_model(self):
        original = self.manager.parametric_graph
        before_selection = self.manager.project_selection.keys()
        stock_actor = self.plotter.actors['main_part']
        pristine = self.plotter.screenshot().copy()
        self.assertTrue(self.layout.inspect_solid_analysis('isocurve'))
        dialog = self.layout.active_operation_dialog
        self.assertIsNone(dialog.rendered)
        self.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        self.assertIsNotNone(dialog.rendered, dialog.message.text())
        self.assertFalse(dialog.comb.isEnabled())
        names = ISOCURVE_ACTORS[:2]
        self.assertTrue(all(name in self.plotter.actors for name in names))
        self.assertFalse(any(self.plotter.actors[key].GetPickable() for key in names))
        shown = self.plotter.screenshot()
        for color in ((63, 169, 255), (255, 158, 66)):
            pixel_count = np.max(np.abs(shown.astype(int) - np.asarray(color)), axis=2)
            self.assertGreater(np.count_nonzero(pixel_count < 7), 100)
        dialog.u_count.setValue(2)
        self.assertEqual(self.plotter.actors[names[0]].GetMapper().GetInput().GetNumberOfLines(), 2)
        dialog.v_count.setValue(0)
        self.assertNotIn(names[1], self.plotter.actors)
        self.layout.cancel_selection()
        self.assertIsNone(self.layout.active_operation_dialog)
        self.assertFalse(any(name in self.plotter.actors for name in ISOCURVE_ACTORS))
        self.assertIs(self.plotter.actors['main_part'], stock_actor)
        self.assertIs(self.manager.parametric_graph, original)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.project_selection.keys(), before_selection)
        np.testing.assert_array_equal(self.plotter.screenshot(), pristine)

    def test_both_iso_families_and_teeth_are_visible_on_an_opaque_cylinder(self):
        graph, _stock = stock()
        self.manager.install_parametric_graph(graph, record=False)
        camera = self.plotter.camera
        camera.SetPosition(15., 0., 0.)
        camera.SetFocalPoint(0., 0., 0.)
        camera.SetViewUp(0., 0., 1.)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(8.)
        self.plotter.reset_camera_clipping_range()
        self.assertTrue(self.layout.inspect_solid_analysis('isocurve'))
        dialog = self.layout.active_operation_dialog
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(5., 0., 0., 1.)
        renderer.WorldToDisplay()
        self.plotter.iren.interactor.SetEventPosition(*map(round, renderer.GetDisplayPoint()[:2]))
        self.manager._on_click()
        self.assertTrue(dialog.comb.isEnabled())

        def count_pixels():
            rgb = self.plotter.screenshot()[:, :, :3].astype(int)
            return [np.count_nonzero(np.max(np.abs(rgb - np.asarray(color)), axis=2) < 7)
                    for color in ((63, 169, 255), (255, 158, 66), (69, 230, 174))]

        before = count_pixels()
        self.assertGreater(before[0], 100)
        self.assertGreater(before[1], 100)
        self.assertEqual(before[2], 0)
        dialog.comb.setChecked(True)
        side_on = count_pixels()
        self.assertGreater(side_on[0], 100)
        self.assertGreater(side_on[2], 100)
        # A precisely side-on orange circle and its green outer comb can
        # project to the same screen row; resolve the two in an oblique view.
        camera.SetPosition(15., 0., 7.)
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        oblique = count_pixels()
        self.assertGreater(min(oblique), 100, oblique)
        self.layout.cancel_selection()

    def test_named_browser_surface_real_curvature_teeth_quad_and_close_without_persistence(self):
        base, stock_step = stock()
        skin = step_from_stock(base, 0.)
        original = base.inserting(1, [skin])
        self.manager.install_parametric_graph(original, record=False)
        self.manager.document_units = 'cm'
        browser = self.layout.model_browser = ModelBrowser(self.layout.window)
        scene = self.layout.surface_body_scene = SurfaceBodyScene(self.plotter)
        browser.command_requested.connect(self.layout.run_browser_command)
        self.addCleanup(browser.command_requested.disconnect)
        browser.refresh(self.manager)
        scene.sync(original)
        browser.set_surface_body_rows(scene.rows)
        source = scene.actors[skin.id]
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        try:
            next(a for a in context.actions() if a.text() == 'Isocurve Analysis…').trigger()
        finally:
            context.deleteLater()
        dialog = self.layout.active_operation_dialog
        self.assertTrue(dialog.comb.isEnabled())
        self.assertIn('2 cm⁻¹', dialog.message.text())
        dialog.comb.setChecked(True)
        name = ISOCURVE_ACTORS[2]
        actor = self.plotter.actors[name]
        native_mesh = actor.GetMapper().GetInput()
        self.assertGreater(native_mesh.GetNumberOfLines(), 180)
        self.assertFalse(actor.GetPickable())
        view = MultiViewScene(self.plotter)
        self.addCleanup(view.close)
        view.set_layout('quad')
        self.plotter.render()
        for pane in view.secondary.values():
            self.assertIsNotNone(pane.mirror.actor(name))
        dialog.v_count.setValue(0)
        self.assertFalse(dialog.comb.isEnabled())
        self.assertNotIn(name, self.plotter.actors)
        dialog.v_count.setValue(3)
        self.assertIn(name, self.plotter.actors)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Close).click()
        self.plotter.render()
        self.assertIsNone(self.layout.active_operation_dialog)
        for key in ISOCURVE_ACTORS:
            self.assertNotIn(key, self.plotter.actors)
            for pane in view.secondary.values():
                self.assertIsNone(pane.mirror.actor(key))
        self.assertIs(scene.actors[skin.id], source)
        self.assertIs(self.manager.parametric_graph, original)
        self.assertFalse(self.manager.graph_undo)
