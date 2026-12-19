"""Exact cylindrical end extension and its real Browser/Timeline route."""
from dataclasses import replace
import json
import math
from pathlib import Path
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
from UI.main.offset_surface_dialog import CylindricalExtendDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.cylindrical_surface_extend import (CYLINDER_SECTOR_EXTEND, RIM_END, RIM_START,
                                                cylindrical_extend_rims, cylindrical_extension_band,
                                                extend_cylindrical_side)
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import convert_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import CYLINDER_EXTEND_KIND, SurfaceBody


def source_graph():
    base, stock_feature = stock()
    side = step_from_stock(base, 'amount')
    return base.inserting(1, [side]), stock_feature, side


def extension(skin, end=RIM_END, distance='amount'):
    return Feature.create('Extend exact circular rim', CYLINDER_EXTEND_KIND,
                          {'rim': end, 'distance': distance}, skin.id)


class CylindricalExtendModelTest(unittest.TestCase):
    def test_native_transformed_end_rims_exact_boundary_area_and_unchanged_orientation(self):
        frame = gp_Ax3(gp_Pnt(1., 2., 3.), gp_Dir(1., -2., 3.), gp_Dir(2., 1., 0.))
        support = gp_Cylinder(frame, 5.)
        side = cad.Face(BRepBuilderAPI_MakeFace(support, 0., math.tau, -2., 7.).Face())
        origin = cad.Vector(frame.Location().Coord())
        axis = cad.Vector(frame.Direction().Coord())
        radial = cad.Vector(frame.XDirection().Coord())
        for original in (side, -side):
            surface = SurfaceBody(original)
            evidence = _brep(original)
            for rim, interval, fixed_rim in ((RIM_START, (-5., 7.), RIM_END), (RIM_END, (-2., 10.), RIM_START)):
                with self.subTest(rim=rim, orientation=original.wrapped.Orientation()):
                    derived = extend_cylindrical_side(surface, rim, 3.)
                    self.assertTrue(derived.face.is_valid)
                    self.assertFalse(derived.face.is_same(original))
                    self.assertFalse(derived.face.solids())
                    self.assertEqual(radius(derived.face), 5.)
                    self.assertAlmostEqual(derived.face.area, 120. * math.pi)
                    rims = dict(cylindrical_extend_rims(derived))
                    self.assertEqual({key: round((edge.arc_center - origin).dot(axis), 7) for key, edge in rims.items()},
                                     dict(zip((RIM_START, RIM_END), interval)))
                    self.assertTrue(all(edge.is_closed and math.isclose(edge.radius, 5.) for edge in rims.values()))
                    anchor = dict(cylindrical_extend_rims(surface))[fixed_rim]
                    self.assertLess((rims[fixed_rim].arc_center - anchor.arc_center).length, 1.e-8)
                    self.assertFalse(rims[fixed_rim].is_same(anchor))
                    probe = origin + axis + radial * 5
                    self.assertAlmostEqual(derived.face.normal_at(probe).dot(original.normal_at(probe)), 1.)
                    band = cylindrical_extension_band(surface, derived, rim)
                    self.assertAlmostEqual(band.area, 30. * math.pi)
                    self.assertEqual(_brep(original), evidence)
        for distance in (0., -2., 1.e-10, True, math.nan, math.inf, 2.e8):
            with self.assertRaisesRegex(ValueError, 'positive outward'):
                extend_cylindrical_side(SurfaceBody(side), RIM_START, distance)
        with self.assertRaisesRegex(ValueError, 'actual circular rims'):
            extend_cylindrical_side(SurfaceBody(side), 'longitudinal', 2.)
        sector = cad.Face(BRepBuilderAPI_MakeFace(support, 0., 1., 0., 7.).Face())
        with self.assertRaisesRegex(ValueError, '360°'):
            extend_cylindrical_side(SurfaceBody(sector), RIM_END, 3.)
        with self.assertRaisesRegex(ValueError, 'exact cylindrical side'):
            extend_cylindrical_side(SurfaceBody(cad.Face.make_rect(2., 3.)), RIM_END, 3.)
        vertical = next(f for f in cad.Cylinder(5., 6.).faces() if f.geom_type == cad.GeomType.CYLINDER)
        pierced = vertical.cut(cad.Box(3., 2., 2.).moved(cad.Pos(0., 4.8, 0.)))
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            extend_cylindrical_side(SurfaceBody(pierced), RIM_END, 3.)

    def test_tilted_sector_extends_selected_rim_preserving_angular_ends(self):
        frame = gp_Ax3(gp_Pnt(1., 2., 3.), gp_Dir(1., -2., 3.), gp_Dir(2., 1., 0.))
        angle = 1.5
        side = cad.Face(BRepBuilderAPI_MakeFace(gp_Cylinder(frame, 5.), .25, .25 + angle, -2., 7.).Face())
        axis = cad.Vector(frame.Direction().Coord())
        origin = cad.Vector(frame.Location().Coord())
        for original in (side, -side):
            surface = SurfaceBody(original)
            before = _brep(original)
            for rim, fixed, expected in ((RIM_START, RIM_END, -5.), (RIM_END, RIM_START, 10.)):
                result = extend_cylindrical_side(surface, rim, 3., sector=True)
                rims = dict(cylindrical_extend_rims(result, sector=True))
                anchor = dict(cylindrical_extend_rims(surface, sector=True))[fixed]
                self.assertAlmostEqual(result.face.area, 5. * angle * 12., places=6)
                self.assertAlmostEqual((rims[rim].arc_center - origin).dot(axis), expected, places=6)
                self.assertLess((rims[fixed].arc_center - anchor.arc_center).length, 1.e-7)
                self.assertTrue(all(not edge.is_closed and abs(edge.length - 5. * angle) < 1.e-7
                                    for edge in rims.values()))
                self.assertAlmostEqual(cylindrical_extension_band(surface, result, rim).area, 5. * angle * 3.,
                                       places=6)
                self.assertEqual(_brep(original), before)

    def test_sector_extend_v190_reopens_same_rim_and_solid(self):
        base = convert_snapshot(cad.Solid.make_cylinder(5., 6., angle=120.), [], [], [])
        side = step_from_stock(base, 0.)
        extended = Feature.create('Extend sector', CYLINDER_EXTEND_KIND,
                                  {'rim': RIM_END, 'distance': 3., CYLINDER_SECTOR_EXTEND: True}, side.id)
        built = base.inserting(1, [side, extended])
        self.assertIs(built.latest_solid, base.latest_solid)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'extend-sector.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 190)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertAlmostEqual(restored.results[extended.id].face.area, 5. * math.tau / 3. * 9., places=6)

    def test_archive_version_requires_extend_in_every_graph_slot(self):
        graph, _, skin = source_graph()
        built = graph.inserting(2, [extension(skin)])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'extend.fcad'
            forged = Path(directory) / 'wrong-version.fcad'
            for location in ('unchanged', 'live', 'undo', 'redo'):
                base = built if location == 'live' else graph
                history = {key: [built.to_data()] if location == key else [] for key in ('undo', 'redo')}
                save_snapshot(path, base.latest_solid, [], [], feature_graph=base, graph_history=history)
                with ZipFile(path) as archive, ZipFile(forged, 'w') as output:
                    for name in archive.namelist():
                        value = archive.read(name)
                        if name == 'manifest.json':
                            manifest = json.loads(value)
                            self.assertEqual(manifest['version'], 20 if location == 'unchanged' else 28)
                            manifest['version'] = 28 if location == 'unchanged' else 20
                            value = json.dumps(manifest)
                        output.writestr(name, value)
                load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                with self.assertRaisesRegex(ValueError, 'ViewCube Front or cylindrical Extend'):
                    load_snapshot(forged)

    def test_associative_upstream_radius_axial_height_and_archive(self):
        graph, _, skin = source_graph()
        step = extension(skin)
        built = graph.inserting(2, [step])
        old_solid = graph.latest_solid
        self.assertIs(built.latest_solid, old_solid)
        self.assertIs(built.results[skin.id], graph.results[skin.id])
        self.assertAlmostEqual(built.results[step.id].face.area, math.tau * 6 * 7)
        self.assertEqual(built.surface_body_steps()[-1][1], step.id)
        built.set_parameters({'radius': '6', 'height': '9', 'amount': '2'})
        changed = built.results[step.id].face
        self.assertAlmostEqual(radius(changed), 8.)
        self.assertAlmostEqual(changed.area, math.tau * 8 * 11.)
        thick = Feature.create('Thicken extended surface', 'thicken_cylindrical_surface',
                               {'base_id': built.latest_solid_id, 'thickness': 1.}, step.id)
        valid_stock = built.inserting(3, [thick])
        self.assertAlmostEqual(valid_stock.latest_solid.solids()[-1].volume, math.pi * 17 * 11.)
        swapped = built.replacing(replace(step, parameters={'rim': RIM_START, 'distance': 3.}))
        source_box = built.results[skin.id].face.bounding_box()
        extended_box = built.results[step.id].face.bounding_box()
        lower_box = swapped.results[step.id].face.bounding_box()
        self.assertAlmostEqual(extended_box.min.Z, source_box.min.Z)
        self.assertAlmostEqual(extended_box.max.Z, source_box.max.Z + 2.)
        self.assertAlmostEqual(lower_box.min.Z, source_box.min.Z - 3.)
        self.assertAlmostEqual(lower_box.max.Z, source_box.max.Z)
        self.assertIn(step.id, built.with_suppression([skin.id], True).blocked)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cylindrical-extend.fcad'
            save_snapshot(path, valid_stock.latest_solid, [], [], feature_graph=valid_stock,
                          graph_history={'undo': [graph.to_data()], 'redo': [swapped.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[step.id].face.area, changed.area)
        self.assertEqual(reopened.features[-2].parameters, {'rim': RIM_END, 'distance': 'amount'})
        self.assertEqual(history, {'undo': [graph.to_data()], 'redo': [swapped.to_data()]})


class CylindricalExtendRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_browser_rim_highlight_band_preview_and_timeline_rebind_both_history_directions(self):
        plotter = pv.Plotter(off_screen=True, window_size=(520, 420))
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
        manager.document_units = 'cm'
        plotter.show(auto_close=False)
        source_actor = scene.actors[skin.id]
        stock_actor = plotter.actors['main_part']
        source_box = graph.results[skin.id].face.bounding_box()
        ghost, highlight = 'extend-cylinder-band-preview', 'extend-cylinder-rim-preview'

        def start_from_browser():
            context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
            try:
                next(a for a in context.actions() if a.text() == 'Extend Cylindrical Surface…').trigger()
            finally:
                context.deleteLater()

        def interact(rim, bounds, *, cancel=False, initial=None):
            def run(dialog):
                self.assertEqual(dialog.rim.currentData(), initial)
                if initial is None:
                    dialog.preview_button.click()
                    self.assertIn('actual circular rims', dialog.message.text())
                    self.assertNotIn(ghost, plotter.actors)
                dialog.rim.setCurrentIndex(dialog.rim.findData(rim))
                selected = plotter.actors[highlight]
                self.assertFalse(selected.GetPickable())
                self.assertAlmostEqual(selected.GetMapper().GetInput().GetBounds()[4],
                                       bounds[0] if rim == RIM_END else bounds[1])
                dialog.distance.setText('-0.2')
                dialog.preview_button.click()
                self.assertIn('positive outward', dialog.message.text())
                self.assertNotIn(ghost, plotter.actors)
                dialog.distance.setText('0.2')
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                band = plotter.actors[ghost]
                self.assertFalse(band.GetPickable())
                actual = band.GetMapper().GetInput().GetBounds()
                self.assertAlmostEqual(actual[4], bounds[0])
                self.assertAlmostEqual(actual[5], bounds[1])
                self.assertIs(scene.actors[skin.id], source_actor)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                return dialog.result()
            return run

        high = (source_box.max.Z, source_box.max.Z + 2.)
        low = (source_box.min.Z - 2., source_box.min.Z)
        with patch.object(CylindricalExtendDialog, 'exec', interact(RIM_END, high, cancel=True)):
            start_from_browser()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn(ghost, plotter.actors)
        self.assertNotIn(highlight, plotter.actors)

        with patch.object(CylindricalExtendDialog, 'exec', interact(RIM_END, high)):
            start_from_browser()
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, CYLINDER_EXTEND_KIND)
        self.assertEqual(step.parameters['rim'], RIM_END)
        self.assertIn(step.id, scene.actors)
        self.assertIs(plotter.actors['main_part'], stock_actor)
        with patch.object(CylindricalExtendDialog, 'exec', interact(RIM_START, low, initial=RIM_END)):
            self.assertTrue(owner.timeline_feature_editor(step, manager.parametric_graph)())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['rim'], RIM_START)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['rim'], RIM_END)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['rim'], RIM_START)
        self.assertIs(scene.actors[skin.id], source_actor)
        self.assertNotIn(ghost, plotter.actors)
        self.assertNotIn(highlight, plotter.actors)
