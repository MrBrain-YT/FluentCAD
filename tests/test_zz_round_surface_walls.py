"""Exact round thickening, persistent associations and spherical trim offsets."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax3, gp_Cone, gp_Dir, gp_Pnt, gp_Sphere
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.offset_surface_dialog import RoundThickenDialog, SphericalOffsetDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.round_surface_thicken import (round_thicken, round_thicken_solid_reference, round_wall,
                                            spherical_offset, spherical_solid_reference)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, ROUND_THICKEN_KIND, SPHERE_OFFSET_KIND, SurfaceBody
from test_planar_patch_surface import _brep


def frame():
    return gp_Ax3(gp_Pnt(12., -5., 8.), gp_Dir(0., .6, .8), gp_Dir(1., 0., 0.))


def side(support, bounds):
    return cad.Face(BRepBuilderAPI_MakeFace(support, *bounds).Face())


def sphere_radii(shape):
    return sorted(BRepAdaptor_Surface(face.wrapped).Sphere().Radius() for face in shape.faces()
                  if face.geom_type == cad.GeomType.SPHERE)


def assert_sphere_radii(case, shape, expected):
    measured = sphere_radii(shape)
    case.assertEqual(len(measured), len(expected))
    for actual, value in zip(measured, expected, strict=True):
        case.assertAlmostEqual(actual, value, places=7)


def shell_volume(omega, r0, r1):
    return omega * (r1 ** 3 - r0 ** 3) / 3.


def sphere_source(include_stock=False, *, whole=False):
    sphere = (cad.Solid.make_sphere(8.) if whole
              else cad.Solid(BRepPrimAPI_MakeSphere(8., -.4, .8, 1.1).Solid()))
    body = sphere
    if include_stock:
        body = cad.Part([sphere, cad.Box(30., 30., 30.), cad.Box(2., 2., 2.).translate((20., 0., 0.))])
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(body)})
    base = FeatureGraph([stock], {'amount': '2'})
    index, = [i for i, face in enumerate(base.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE]
    skin = Feature.create('Spherical skin', EXTRACT_SOLID_FACE_KIND,
                          {'face': solid_face_extraction_reference(base, index)}, stock.id)
    return base.inserting(1, [skin]), stock, skin, index


def wall_step(graph, source, value='amount', *, symmetric=True, target=None, face=None):
    settings = {'base_id': graph.latest_solid_id, 'thickness': value, 'symmetric': symmetric}
    if target is not None:
        settings.update(operation='cut', target_body=target)
    if face is not None:
        settings['face'] = face
    return Feature.create('Round walls', ROUND_THICKEN_KIND, settings, source)


class RoundSurfaceGeometryTest(unittest.TestCase):
    def test_signed_conical_wall_volume_and_unchanged_source(self):
        for semi in (.25, -.25):
            for start, width in ((0., math.tau), (.7, math.tau), (-.8, 2.4)):
                cone = gp_Cone(frame(), semi, 9.)
                original = side(cone, (start, start + width, -1., 12.))
                evidence = _brep(original)
                average = 9. + 5.5 * math.sin(semi)
                for orientation in (1, -1):
                    face = original if orientation == 1 else -original
                    with self.subTest(semi=semi, start=start, width=width, orientation=orientation):
                        solid = round_thicken(SurfaceBody(face), 2.)
                        self.assertAlmostEqual(solid.volume,
                                               face.area * 2. * (1. + orientation * math.cos(semi) / average), places=5)
                        self.assertEqual(len(solid.faces()), 4 if width == math.tau else 6)
                        self.assertTrue(solid.shells()[0].wrapped.Closed())
                        inward = round_thicken(SurfaceBody(face), -2.)
                        self.assertAlmostEqual(inward.volume,
                                               face.area * 2. * (1. - orientation * math.cos(semi) / average), places=5)
                        middle = round_thicken(SurfaceBody(face), 2., symmetric=True)
                        self.assertAlmostEqual(middle.volume, face.area * 2., places=5)
                self.assertEqual(_brep(original), evidence)

    def test_sphere_whole_caps_bands_and_lunes_hold_both_exact_radii(self):
        p = .5 * math.pi
        for lower, upper in ((-.4, .8), (-p, .8), (-.4, p), (-p, p)):
            for u, width in ((0., math.tau), (.7, math.tau), (.7, 1.7), (5.9, 3.8)):
                face = side(gp_Sphere(frame(), 9.), (u, u + width, lower, upper))
                for signed, symmetric, radii in ((2., False, (9., 11.)), (-2., False, (7., 9.)),
                                                  (2., True, (8., 10.))):
                    with self.subTest(lower=lower, upper=upper, u=u, width=width, signed=signed, symmetric=symmetric):
                        result = round_thicken(SurfaceBody(face), signed, symmetric=symmetric)
                        self.assertTrue(result.is_valid)
                        near, far = sphere_radii(result)
                        self.assertAlmostEqual(near, radii[0])
                        self.assertAlmostEqual(far, radii[1])
                        self.assertAlmostEqual(
                            result.volume, shell_volume(width * (math.sin(upper) - math.sin(lower)), *radii),
                            places=5)
                        shells = result.shells()
                        self.assertEqual(len(shells), 2 if (lower, upper, width) == (-p, p, math.tau) else 1)
                        self.assertTrue(all(shell.wrapped.Closed() for shell in shells))

    def test_whole_sphere_has_a_true_empty_interior_even_after_reversal(self):
        center = cad.Vector(frame().Location().Coord())
        face = side(gp_Sphere(frame(), 9.), (0., math.tau, -.5 * math.pi, .5 * math.pi))
        for candidate, radii in ((face, [9., 11.]), (-face, [7., 9.])):
            solid = round_thicken(SurfaceBody(candidate), 2.)
            assert_sphere_radii(self, solid, radii)
            self.assertFalse(solid.is_inside(center))
            self.assertFalse(solid.is_inside(center + cad.Vector(radii[0] - .1, 0., 0.)))
            self.assertTrue(solid.is_inside(center + cad.Vector(sum(radii) / 2., 0., 0.)))
            self.assertFalse(solid.is_inside(center + cad.Vector(radii[1] + .1, 0., 0.)))

    def test_offset_preserves_real_pierced_spherical_boundary(self):
        support = gp_Sphere(gp_Ax3(gp_Pnt(0., 0., 0.), gp_Dir(0., 0., 1.)), 9.)
        face = side(support, (0., 2.7, -.7, .8))
        cutter = cad.Box(2., 3., 2.).translate((0., 8.5, 0.))
        pieces = face.cut(cutter).faces()
        self.assertEqual(len(pieces), 1)
        original = pieces[0]
        self.assertEqual(len(original.inner_wires()), 1)
        evidence = _brep(original)
        for source, sign in ((original, 1), (-original, -1)):
            for amount in (0., 1.3, -1.5):
                shifted = spherical_offset(source, amount)
                radius = BRepAdaptor_Surface(shifted.wrapped).Sphere().Radius()
                factor = radius / 9.
                self.assertAlmostEqual(radius, 9. + sign * amount, places=7)
                self.assertEqual(len(shifted.inner_wires()), 1)
                self.assertFalse(shifted.is_same(source))
                self.assertAlmostEqual(shifted.area, source.area * factor ** 2, places=6)
                original_hole = source.inner_wires()[0]
                new_hole = shifted.inner_wires()[0]
                for edge in original_hole.edges():
                    for t in (0., .23, .53, 1.):
                        self.assertLess(new_hole.distance_to(cad.Vertex(*tuple(edge.position_at(t) * factor))), 1.e-6)
            with self.assertRaisesRegex(ValueError, 'regular spherical'):
                round_thicken(SurfaceBody(source), 1.)
        self.assertEqual(_brep(original), evidence)

    def test_rejects_apex_invalid_units_and_collapsed_radius_without_mutation(self):
        sphere = side(gp_Sphere(frame(), 9.), (0., 2., -.7, .8))
        before = _brep(sphere)
        for value in (True, '1', 0., math.nan, math.inf, 1.e-9, 1.e9):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'finite distance'):
                round_thicken(SurfaceBody(sphere), value)
        for thickness, symmetric in ((-9., False), (18., True)):
            with self.assertRaisesRegex(ValueError, 'collapse'):
                round_thicken(SurfaceBody(sphere), thickness, symmetric=symmetric)
        with self.assertRaisesRegex(ValueError, 'positive total'):
            round_thicken(SurfaceBody(sphere), -1., symmetric=True)
        with self.assertRaisesRegex(ValueError, 'positive total'):
            round_thicken(SurfaceBody(sphere), 1., symmetric=1)
        with self.assertRaisesRegex(ValueError, 'collapse'):
            spherical_offset(sphere, -9.)
        with self.assertRaisesRegex(ValueError, 'exact spherical face'):
            spherical_offset(cad.Face.make_rect(2., 2.), 1.)
        cone = next(f for f in cad.Cone(6., 0., 12.).faces() if f.geom_type == cad.GeomType.CONE)
        with self.assertRaisesRegex(ValueError, 'apex'):
            round_thicken(SurfaceBody(cone), 1.)
        self.assertEqual(_brep(sphere), before)


class RoundSurfaceGraphTest(unittest.TestCase):
    def test_extracted_source_parameters_lineage_edit_and_suppression(self):
        graph, stock, skin, _ = sphere_source()
        exact = graph.results[skin.id]
        step = wall_step(graph, skin.id)
        built = graph.inserting(2, [step])
        self.assertIs(built.results[skin.id], exact)
        original, shell = built.latest_solid.solids()
        self.assertTrue(original.is_same(graph.latest_solid))
        self.assertEqual(built.body_names[step.id], (*graph.body_names[stock.id], f'body:{step.id}'))
        assert_sphere_radii(self, shell, [7., 9.])
        self.assertIn(step.id, built.with_suppression([skin.id], True).blocked)
        built.set_parameters({'amount': '4'})
        assert_sphere_radii(self, built.latest_solid.solids()[1], [6., 10.])
        changed = built.replacing(replace(step, parameters={**step.parameters, 'symmetric': False, 'thickness': -2.}))
        assert_sphere_radii(self, changed.latest_solid.solids()[1], [6., 8.])
        self.assertEqual(changed.body_names[step.id], built.body_names[step.id])

    def test_direct_body_local_ref_never_falls_back_to_another_face(self):
        graph, stock, _, index = sphere_source(include_stock=True)
        source, reference = round_thicken_solid_reference(graph, index)
        self.assertEqual(source, stock.id)
        self.assertEqual(reference['version'], 3)
        self.assertIs(reference['body_frame'], True)
        step = wall_step(graph, source, face=reference)
        result = graph.inserting(2, [step])
        assert_sphere_radii(self, result.latest_solid.solids()[-1], [7., 9.])
        unrelated_index, = [i for i, b in enumerate(graph.latest_solid.solids()) if b.volume > 10000.]
        self.assertNotIn(step.id, result.body_deletion(unrelated_index)[1])
        for damaged in ({'body_frame': False}, {'body_id': 'missing'}, {'kind': 'edge'}):
            with self.subTest(damage=damaged), self.assertRaises(ValueError):
                graph.inserting(2, [replace(step, parameters={**step.parameters, 'face': {**reference, **damaged}})])

    def test_cut_updates_only_the_pinned_stock_and_retains_native_siblings(self):
        graph, stock, skin, _ = sphere_source(include_stock=True)
        target_index, = [i for i, b in enumerate(graph.latest_solid.solids()) if b.volume > 10000.]
        target = graph.body_names[stock.id][target_index]
        step = wall_step(graph, skin.id, target=target)
        exact = graph.results[skin.id]
        before = _brep(exact.face)
        built = graph.inserting(2, [step])
        self.assertIs(built.results[skin.id], exact)
        self.assertEqual(_brep(exact.face), before)
        self.assertEqual(built.body_names[step.id], graph.body_names[stock.id])
        for i, (old, new) in enumerate(zip(graph.latest_solid.solids(), built.latest_solid.solids(), strict=True)):
            if i == target_index:
                self.assertAlmostEqual(old.volume - new.volume,
                                       shell_volume(1.1 * (math.sin(.8) - math.sin(-.4)), 7., 9.), places=6)
                self.assertFalse(old.is_same(new))
            else:
                self.assertTrue(old.is_same(new))
        cases = ('missing', next(n for i, n in enumerate(graph.body_names[stock.id])
                                 if i != target_index and graph.latest_solid.solids()[i].volume < 10.))
        for rejected in cases:
            with self.assertRaisesRegex(ValueError, 'missing or ambiguous|does not remove'):
                built.replacing(replace(step, parameters={**step.parameters, 'target_body': rejected}))

    def test_unrelated_or_forged_snapshot_versions_fail_closed_and_redo_replays(self):
        graph, stock, skin, index = sphere_source()
        source, reference = spherical_solid_reference(graph, index)
        offset = Feature.create('Spherical Offset', SPHERE_OFFSET_KIND, {'distance': 1., 'face': reference}, source)
        shifted = graph.inserting(2, [offset])
        wall = wall_step(shifted, offset.id)
        built = shifted.inserting(3, [wall])
        assert_sphere_radii(self, built.latest_solid.solids()[-1], [8., 10.])
        with TemporaryDirectory() as work:
            for label in ('live', 'undo', 'redo'):
                active = built if label == 'live' else graph
                history = {key: [built.to_data()] if key == label else [] for key in ('undo', 'redo')}
                path = Path(work, label + '.fcad')
                bad = Path(work, label + '-forged.fcad')
                save_snapshot(path, active.latest_solid, [], [], feature_graph=active, graph_history=history)
                _, _, _, loaded, serialized = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                self.assertEqual(loaded.to_data(), active.to_data())
                self.assertEqual(serialized, history)
                with ZipFile(path) as a, ZipFile(bad, 'w') as destination:
                    for member in a.namelist():
                        value = a.read(member)
                        if member == 'manifest.json':
                            data = json.loads(value)
                            self.assertEqual(data['version'], 259)
                            data['version'] = 258
                            value = json.dumps(data)
                        destination.writestr(member, value)
                with self.assertRaisesRegex(ValueError, 'round surface archive version'):
                    load_snapshot(bad)

    def test_offset_and_thicken_without_any_remaining_solid(self):
        graph, stock, skin, _ = sphere_source()
        delete = Feature.create('Delete', 'delete_body', {'body_id': graph.body_names[stock.id][0]}, stock.id)
        graph = graph.inserting(2, [delete])
        self.assertIsNone(graph.latest_solid)
        offset = Feature.create('Independent copy', SPHERE_OFFSET_KIND, {'distance': 0.}, skin.id)
        graph = graph.inserting(3, [offset])
        step = wall_step(graph, offset.id)
        built = graph.inserting(4, [step])
        self.assertEqual(built.body_names[step.id], (f'body:{step.id}',))
        assert_sphere_radii(self, built.latest_solid, [7., 9.])


class RoundSurfaceViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.plotter = plotter = pv.Plotter(off_screen=True, window_size=(520, 440))
        self.addCleanup(plotter.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        self.manager = manager = owner.action_manager = ActionManager(plotter)
        self.browser = browser = owner.model_browser = ModelBrowser(owner.window)
        self.scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        manager.timeline_callback = refresh

    def install(self, graph):
        self.manager.install_parametric_graph(graph)
        self.plotter.show(auto_close=False)
        self.assertIs(self.manager.parametric_graph, graph)

    def menu_action(self, label):
        context = self.browser._object_menu(self.browser.groups['Surface Bodies'].child(0))
        try:
            next(item for item in context.actions() if item.text() == label).trigger()
        finally:
            context.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(context, QtCore.QEvent.DeferredDelete)

    def test_browser_thicken_cancel_commit_edit_and_undo(self):
        graph, _, skin, _ = sphere_source()
        self.install(graph)
        preview = 'round-thicken-preview'
        actor = self.scene.actors[skin.id]

        def execute(thickness, *, symmetric, cancel=False):
            def run(dialog):
                dialog.direction.setCurrentIndex(dialog.direction.findData(symmetric))
                dialog.distance.setText('-8')
                dialog.preview_button.click()
                self.assertIsNone(dialog.candidate)
                self.assertNotIn(preview, self.plotter.actors)
                dialog.distance.setText(str(thickness))
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                self.assertNotEqual(dialog.candidate.to_data(), self.manager.parametric_graph.to_data())
                self.assertFalse(self.plotter.actors[preview].GetPickable())
                self.assertFalse(self.plotter.actors[preview].GetUseBounds())
                self.assertIs(self.scene.actors[skin.id], actor)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                return dialog.result()
            return run

        with patch.object(RoundThickenDialog, 'exec', execute(2, symmetric=True, cancel=True)):
            self.menu_action('Thicken…')
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn(preview, self.plotter.actors)
        with patch.object(RoundThickenDialog, 'exec', execute(2, symmetric=True)):
            self.menu_action('Thicken…')
        self.assertEqual(len(self.manager.graph_undo), 1)
        created = self.manager.parametric_graph
        step = created.features[-1]
        self.assertEqual(step.kind, ROUND_THICKEN_KIND)
        assert_sphere_radii(self, created.latest_solid.solids()[-1], [7., 9.])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(len(self.manager.current_part.solids()), 1)
        self.assertTrue(self.manager.redo_solid())
        with patch.object(RoundThickenDialog, 'exec', execute(-2, symmetric=False)):
            self.assertTrue(self.owner.timeline_feature_editor(step, self.manager.parametric_graph)())
        edited = self.manager.parametric_graph
        self.assertEqual(edited.features[-1].id, step.id)
        assert_sphere_radii(self, edited.latest_solid.solids()[-1], [6., 8.])
        self.assertIs(self.scene.actors[skin.id], actor)
        self.assertNotIn(preview, self.plotter.actors)

    def test_preview_switched_document_never_publishes_to_wrong_tab(self):
        graph, _, skin, _ = sphere_source()
        self.install(graph)
        self.owner.documents = tabs = Mock()
        tabs.current = object()
        preview = 'round-thicken-preview'

        def run(dialog):
            dialog.distance.setText('2')
            dialog.preview_button.click()
            self.assertIn(preview, self.plotter.actors)
            tabs.current = object()
            dialog.distance.setText('3')
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertNotIn(preview, self.plotter.actors)
            self.assertIn('model changed', dialog.message.text())
            return QtWidgets.QDialog.Rejected

        with patch.object(RoundThickenDialog, 'exec', run):
            self.assertFalse(self.owner.open_thicken_surface(surface_id=skin.id))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)

    def test_explicit_symmetric_cut_preview_restores_stock_on_cancel(self):
        graph, stock, skin, _ = sphere_source(include_stock=True)
        self.install(graph)
        target_i, = [i for i, b in enumerate(graph.latest_solid.solids()) if b.volume > 10000.]
        target = graph.body_names[stock.id][target_i]
        preview = 'round-thicken-preview'
        stock_actor = self.plotter.actors['main_part']
        mapper = stock_actor.GetMapper()
        original = mapper.GetInput()

        def run(dialog):
            dialog.direction.setCurrentIndex(dialog.direction.findData(True))
            dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
            self.assertTrue(dialog.direction.currentData())
            self.assertTrue(dialog.direction.isEnabled())
            dialog.distance.setText('2')
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('solid target', dialog.message.text())
            dialog.target.setCurrentIndex(dialog.target.findData(target))
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIn(preview, self.plotter.actors)
            self.assertLess(mapper.GetInput().GetNumberOfCells(), original.GetNumberOfCells())
            return QtWidgets.QDialog.Rejected

        with patch.object(RoundThickenDialog, 'exec', run):
            self.assertFalse(self.owner.open_thicken_surface(surface_id=skin.id))
        self.assertIs(mapper.GetInput(), original)
        self.assertNotIn(preview, self.plotter.actors)
        self.assertIs(self.manager.parametric_graph, graph)

    def test_surface_offset_context_and_timeline_edit_use_native_sphere(self):
        graph, _, skin, _ = sphere_source()
        self.install(graph)
        old = self.scene.actors[skin.id]
        preview = 'spherical-offset-preview'

        def run(distance):
            def execute(dialog):
                self.assertTrue(dialog.property('anchorUnderCube'))
                dialog.distance.setText(str(distance))
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                self.assertFalse(self.plotter.actors[preview].GetPickable())
                self.assertIs(self.scene.actors[skin.id], old)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                return dialog.result()
            return execute

        with patch.object(SphericalOffsetDialog, 'exec', run(0)):
            self.menu_action('Offset Spherical Surface…')
        step = self.manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, SPHERE_OFFSET_KIND)
        self.assertEqual(step.parameters, {'distance': '0'})
        self.assertFalse(self.manager.parametric_graph.results[skin.id].face.is_same(
            self.manager.parametric_graph.results[step.id].face))
        with patch.object(SphericalOffsetDialog, 'exec', run(-1)):
            self.assertTrue(self.owner.timeline_feature_editor(step, self.manager.parametric_graph)())
        new = self.manager.parametric_graph
        self.assertEqual(new.features[-1].id, step.id)
        self.assertAlmostEqual(round_wall(new.results[step.id].face).radius, 7.)
        self.assertNotIn(preview, self.plotter.actors)
        self.assertIs(self.scene.actors[skin.id], old)

    def test_selected_solid_face_round_thicken_stores_the_direct_body_ref(self):
        graph, stock, _, index = sphere_source(whole=True)
        self.install(graph)
        self.manager.selected_face_id = index

        def run(dialog):
            dialog.distance.setText('1.5')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(RoundThickenDialog, 'exec', run):
            self.assertTrue(self.owner.open_thicken_surface())
        built = self.manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.input_id, stock.id)
        self.assertEqual(step.parameters['face']['body_id'], graph.body_names[stock.id][0])
        assert_sphere_radii(self, built.latest_solid.solids()[-1], [8., 9.5])
