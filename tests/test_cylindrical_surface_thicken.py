"""Exact native cylindrical thickening and its Browser-to-archive workflow."""
from dataclasses import replace
import math
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_cylindrical_surface_offset import radius, stock, step_from_stock
from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.offset_surface_dialog import CylindricalThickenDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.cylindrical_surface_thicken import (CYLINDRICAL_SECTOR_THICKEN, CYLINDRICAL_THICKEN_KIND,
                                               SYMMETRIC_CYLINDRICAL_THICKEN_KIND,
                                               cylindrical_thicken)
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import convert_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody


def source_graph():
    base, stock_feature = stock()
    skin = step_from_stock(base, 0.)
    return base.inserting(1, [skin]), stock_feature, skin


def feature(graph, skin, thickness='amount'):
    return Feature.create('Tube from exact skin', CYLINDRICAL_THICKEN_KIND,
                          {'base_id': graph.latest_solid_id, 'thickness': thickness}, skin.id)


class CylindricalThickenModelTest(unittest.TestCase):
    def test_tilted_translated_side_positive_negative_and_reversed_native_normals(self):
        frame = gp_Ax3(gp_Pnt(1., 2., 3.), gp_Dir(1., 1., 2.), gp_Dir(1., -1., 0.))
        support = gp_Cylinder(frame, 5.)
        side = cad.Face(BRepBuilderAPI_MakeFace(support, 0., math.tau, -2., 4.).Face())
        origin = cad.Vector(frame.Location().Coord())
        axis = cad.Vector(frame.Direction().Coord())
        radial = cad.Vector(frame.XDirection().Coord())
        for sign, face in ((1, side), (-1, -side)):
            evidence = _brep(face)
            for thickness in (2., -2.):
                with self.subTest(sign=sign, thickness=thickness):
                    result = cylindrical_thicken(SurfaceBody(face), thickness)
                    self.assertTrue(result.is_valid)
                    self.assertEqual(len(result.shells()), 1)
                    self.assertTrue(result.shells()[0].wrapped.Closed())
                    lo, hi = sorted((5., 5. + sign * thickness))
                    walls = [f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]
                    self.assertEqual([round(radius(f), 6) for f in sorted(walls, key=radius)], [lo, hi])
                    caps = [f for f in result.faces() if f.geom_type == cad.GeomType.PLANE]
                    self.assertEqual(len(caps), 2)
                    self.assertEqual([round(x, 6) for x in sorted((f.center() - origin).dot(axis) for f in caps)], [-2., 4.])
                    self.assertTrue(all(len(f.inner_wires()) == 1 for f in caps))
                    self.assertAlmostEqual(result.volume, math.pi * (hi ** 2 - lo ** 2) * 6.)
                    self.assertTrue(result.is_inside(origin + axis + radial * ((lo + hi) / 2)))
                    self.assertFalse(result.is_inside(origin + axis))
                    self.assertFalse(result.is_inside(origin + axis * 5 + radial * ((lo + hi) / 2)))
                    self.assertEqual(_brep(face), evidence)
        for degenerate in (0., 1.e-8, math.inf, math.nan, True, '1'):
            with self.assertRaisesRegex(ValueError, 'finite non-zero'):
                cylindrical_thicken(SurfaceBody(side), degenerate)
        with self.assertRaisesRegex(ValueError, 'collapse'):
            cylindrical_thicken(SurfaceBody(side), -5.)
        sector = cad.Face(BRepBuilderAPI_MakeFace(support, 0., 1.5, -2., 4.).Face())
        with self.assertRaisesRegex(ValueError, '360°'):
            cylindrical_thicken(SurfaceBody(sector), 1.)
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            cylindrical_thicken(SurfaceBody(cad.Face.make_rect(10., 10.)), 1.)
        vertical = next(f for f in cad.Cylinder(5., 6.).faces() if f.geom_type == cad.GeomType.CYLINDER)
        pierced = vertical.cut(cad.Box(3., 2., 2.).moved(cad.Pos(0., 4.8, 0.)))
        self.assertEqual(len(pierced.inner_wires()), 1)
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            cylindrical_thicken(SurfaceBody(pierced), 1.)

    def test_tilted_sector_symmetric_and_signed_new_bodies_are_exact(self):
        frame = gp_Ax3(gp_Pnt(1., 2., 3.), gp_Dir(1., 1., 2.), gp_Dir(1., -1., 0.))
        angle, height = 1.5, 6.
        side = cad.Face(BRepBuilderAPI_MakeFace(gp_Cylinder(frame, 5.), .25, .25 + angle, -2., 4.).Face())
        for sym, thickness, bounds in ((True, 2., (4., 6.)), (False, 1., (5., 6.)), (False, -1., (4., 5.))):
            with self.subTest(sym=sym, thickness=thickness):
                evidence = _brep(side)
                solid = cylindrical_thicken(SurfaceBody(side), thickness, symmetric=sym, sector=True)
                self.assertEqual(len(solid.faces()), 6)
                walls = sorted(radius(face) for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)
                self.assertEqual([round(x, 6) for x in walls], list(bounds))
                low, high = bounds
                self.assertAlmostEqual(solid.volume, angle / 2. * (high**2 - low**2) * height, places=6)
                self.assertEqual(_brep(side), evidence)

    def test_symmetric_sector_archive_v189_keeps_source_and_native_lineage(self):
        original = cad.Solid.make_cylinder(5., 6., angle=120.)
        base = convert_snapshot(original, [], [], [])
        skin = step_from_stock(base, 0.)
        graph = base.inserting(1, [skin])
        thick = Feature.create('Symmetric sector', SYMMETRIC_CYLINDRICAL_THICKEN_KIND,
                               {'base_id': graph.latest_solid_id, 'thickness': 2., CYLINDRICAL_SECTOR_THICKEN: True},
                               skin.id)
        built = graph.inserting(2, [thick])
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, math.tau / 3. * 10. * 6., places=6)
        self.assertIs(built.results[skin.id], graph.results[skin.id])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'thick-sector.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 189)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.body_names[thick.id], built.body_names[thick.id])
        self.assertAlmostEqual(restored.latest_solid.solids()[-1].volume, built.latest_solid.solids()[-1].volume)

    def test_association_exact_independent_lineage_undo_archive_and_rebuild(self):
        graph, stock_feature, skin = source_graph()
        before = graph.results[skin.id]
        step = feature(graph, skin)
        built = graph.inserting(2, [step])
        stock_body, tube = built.latest_solid.solids()
        self.assertTrue(stock_body.is_same(graph.latest_solid.solids()[0]))
        self.assertIs(built.results[skin.id], before)
        self.assertAlmostEqual(tube.volume, math.pi * 11 * 6)
        names = built.body_names[step.id]
        self.assertEqual(names, (*graph.body_names[stock_feature.id], f'body:{step.id}'))
        self.assertNotIn(step.id, built.body_deletion(0)[1])
        self.assertIn(step.id, built.body_deletion(1)[1])
        edited = built.replacing(replace(step, parameters={**step.parameters, 'thickness': -2.}))
        stock_body, tube = edited.latest_solid.solids()
        self.assertTrue(stock_body.is_same(graph.latest_solid.solids()[0]))  # overlaps intentionally, no Join
        self.assertAlmostEqual(tube.volume, math.pi * 16 * 6)
        self.assertEqual(edited.body_names[step.id], names)
        self.assertIn(step.id, built.with_suppression([skin.id], True).blocked)
        for unsupported in ({'symmetric': True}, {'operation': 'cut', 'target_body': names[0]}):
            with self.assertRaisesRegex(ValueError, 'one-sided New Body'):
                built.replacing(replace(step, parameters={**step.parameters, **unsupported}))
        # Real upstream radius, axial trim and material thickness all move.
        built.set_parameters({'radius': '6', 'height': '8', 'amount': '2'})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, math.pi * 28 * 8)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tube.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': [edited.to_data()]})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 25)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.body_names[step.id], names)
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, math.pi * 28 * 8)
        self.assertEqual(history, {'undo': [graph.to_data()], 'redo': [edited.to_data()]})

        delete = Feature.create('Remove original stock', 'delete_body', {'body_id': names[0]}, stock_feature.id)
        only_skin = graph.inserting(2, [delete])
        self.assertIsNone(only_skin.latest_solid)
        first = feature(only_skin, skin)
        first_body = only_skin.inserting(3, [first])
        self.assertEqual(first_body.body_names[first.id], (f'body:{first.id}',))
        self.assertAlmostEqual(first_body.latest_solid.volume, math.pi * 11 * 6)


class CylindricalThickenRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_browser_preview_cancel_commit_timeline_edit_and_both_history_directions(self):
        plotter = pv.Plotter(off_screen=True, window_size=(480, 400))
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
        graph, _, skin = source_graph()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        actor = scene.actors[skin.id]
        preview = 'cylindrical-thicken-preview'

        def browser_command():
            context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
            try:
                next(item for item in context.actions() if item.text() == 'Thicken…').trigger()
            finally:
                context.deleteLater()

        def interact(amount, expected_radius, *, cancel=False):
            def run(dialog):
                dialog.distance.setText('-5')
                dialog.preview_button.click()
                self.assertIn('collapse', dialog.message.text())
                self.assertNotIn(preview, plotter.actors)
                dialog.distance.setText(str(amount))
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                ghost = plotter.actors[preview]
                self.assertFalse(ghost.GetPickable())
                self.assertAlmostEqual(ghost.GetMapper().GetInput().GetBounds()[1], expected_radius, delta=.15)
                self.assertIs(scene.actors[skin.id], actor)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                return dialog.result()
            return run

        with patch.object(CylindricalThickenDialog, 'exec', interact(2, 7., cancel=True)):
            browser_command()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        self.assertFalse(manager.graph_undo)
        with patch.object(CylindricalThickenDialog, 'exec', interact(2, 7.)):
            browser_command()
        created = manager.parametric_graph
        step = created.features[-1]
        self.assertEqual(step.kind, CYLINDRICAL_THICKEN_KIND)
        self.assertAlmostEqual(created.latest_solid.solids()[-1].volume, math.pi * 24 * 6)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)

        with patch.object(CylindricalThickenDialog, 'exec', interact(-2, 5.)):
            self.assertTrue(owner.timeline_feature_editor(step, manager.parametric_graph)())
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, math.pi * 16 * 6)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, math.pi * 24 * 6)
        self.assertNotIn(preview, plotter.actors)
        self.assertIs(scene.actors[skin.id], actor)

        def symmetric_edit(dialog):
            self.assertFalse(dialog.direction.currentData())
            dialog.distance.setText('4')
            dialog.preview_button.click()
            self.assertIn(preview, plotter.actors)
            dialog.direction.setCurrentIndex(dialog.direction.findData(True))
            self.assertNotIn(preview, plotter.actors)
            self.assertIsNone(dialog.candidate)
            for invalid, reason in (('-4', 'positive total thickness'), ('10', 'collapse')):
                dialog.distance.setText(invalid)
                dialog.preview_button.click()
                self.assertIsNone(dialog.candidate)
                self.assertIn(reason, dialog.message.text())
            dialog.distance.setText('4')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertAlmostEqual(plotter.actors[preview].GetMapper().GetInput().GetBounds()[1], 7., delta=.15)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(CylindricalThickenDialog, 'exec', symmetric_edit):
            browser_command()
        direct = manager.parametric_graph.features[-1]
        self.assertEqual(direct.kind, SYMMETRIC_CYLINDRICAL_THICKEN_KIND)
        self.assertEqual(len(manager.current_part.solids()), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        with patch.object(CylindricalThickenDialog, 'exec', symmetric_edit):
            self.assertTrue(owner.timeline_feature_editor(step, manager.parametric_graph)())
        symmetric_step = manager.parametric_graph.features[-1]
        self.assertEqual(symmetric_step.id, step.id)
        self.assertEqual(symmetric_step.kind, SYMMETRIC_CYLINDRICAL_THICKEN_KIND)
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, math.pi * 40 * 6)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].kind, CYLINDRICAL_THICKEN_KIND)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].kind, SYMMETRIC_CYLINDRICAL_THICKEN_KIND)

        def inspect_mode(dialog):
            self.assertTrue(dialog.direction.currentData())
            self.assertEqual(dialog.distance.text(), '4')
            return QtWidgets.QDialog.Rejected

        with patch.object(CylindricalThickenDialog, 'exec', inspect_mode):
            self.assertFalse(owner.timeline_feature_editor(symmetric_step, manager.parametric_graph)())
        self.assertIs(scene.actors[skin.id], actor)
        self.assertNotIn(preview, plotter.actors)


class SymmetricCylindricalThickenModelTest(unittest.TestCase):
    def test_both_sides_are_exact_independent_of_source_orientation_and_keep_trim_planes(self):
        frame = gp_Ax3(gp_Pnt(-3., 2., 7.), gp_Dir(-1., 2., 3.), gp_Dir(2., 1., 0.))
        support = gp_Cylinder(frame, 5.)
        face = cad.Face(BRepBuilderAPI_MakeFace(support, 0., math.tau, -2., 9.).Face())
        origin = cad.Vector(frame.Location().Coord())
        axis = cad.Vector(frame.Direction().Coord())
        radial = cad.Vector(frame.XDirection().Coord())
        for source in (face, -face):
            evidence = _brep(source)
            solid = cylindrical_thicken(SurfaceBody(source), 4., symmetric=True)
            self.assertTrue(solid.is_valid)
            self.assertTrue(solid.shells()[0].wrapped.Closed())
            walls = [f for f in solid.faces() if f.geom_type == cad.GeomType.CYLINDER]
            ends = [f for f in solid.faces() if f.geom_type == cad.GeomType.PLANE]
            self.assertEqual(sorted(round(radius(f), 8) for f in walls), [3., 7.])
            self.assertEqual(sorted(round((f.center() - origin).dot(axis), 8) for f in ends), [-2., 9.])
            self.assertAlmostEqual(solid.volume, math.pi * 40 * 11)
            self.assertFalse(any(edge.is_same(original) for edge in solid.edges() for original in source.edges()))
            for inside in (3.01, 4.9, 5.1, 6.99):
                self.assertTrue(solid.is_inside(origin + axis + radial * inside))
            for outside in (0., 2.99, 7.01):
                self.assertFalse(solid.is_inside(origin + axis + radial * outside))
            self.assertEqual(_brep(source), evidence)
        for invalid in (-4., 0., math.nan, math.inf, True):
            with self.assertRaisesRegex(ValueError, 'positive total thickness'):
                cylindrical_thicken(SurfaceBody(face), invalid, symmetric=True)
        for collapse in (10., 11.):
            with self.assertRaisesRegex(ValueError, 'collapse the inner'):
                cylindrical_thicken(SurfaceBody(face), collapse, symmetric=True)
        arc = cad.Face(BRepBuilderAPI_MakeFace(support, 0., 1.5, -2., 9.).Face())
        with self.assertRaisesRegex(ValueError, '360°'):
            cylindrical_thicken(SurfaceBody(arc), 4., symmetric=True)
        vertical = next(f for f in cad.Cylinder(5., 6.).faces() if f.geom_type == cad.GeomType.CYLINDER)
        pierced = vertical.cut(cad.Box(3., 2., 2.).moved(cad.Pos(0., 4.8, 0.)))
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            cylindrical_thicken(SurfaceBody(pierced), 4., symmetric=True)

    def test_parameter_rebuild_stable_identity_and_archive_with_symmetric_in_history(self):
        graph, stock_feature, skin = source_graph()
        step = replace(feature(graph, skin), kind=SYMMETRIC_CYLINDRICAL_THICKEN_KIND)
        built = graph.inserting(2, [step])
        names = (*graph.body_names[stock_feature.id], f'body:{step.id}')
        self.assertEqual(built.body_names[step.id], names)
        self.assertIs(built.results[skin.id], graph.results[skin.id])
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, math.pi * 10 * 6)
        self.assertNotIn(step.id, built.body_deletion(0)[1])
        self.assertIn(step.id, built.body_deletion(1)[1])
        with self.assertRaisesRegex(ValueError, 'only New Body'):
            built.replacing(replace(step, parameters={**step.parameters, 'operation': 'cut'}))
        built.set_parameters({'radius': '7', 'height': '8', 'amount': '4'})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, math.pi * 56 * 8)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'symmetric.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': [built.to_data()]})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 26)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.features[-1].kind, SYMMETRIC_CYLINDRICAL_THICKEN_KIND)
        self.assertEqual(reopened.body_names[step.id], names)
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, math.pi * 56 * 8)
        self.assertEqual(history, {'undo': [graph.to_data()], 'redo': [built.to_data()]})
