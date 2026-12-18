"""Selected-face Screw Boss: exact solids, strict refs, native UI and archive."""
import json
import math
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import zipfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
import pyvista as pv

from UI.main.plastic_screw_boss_dialog import ScrewBossDialog, open_screw_boss
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.plastic_screw_boss import PLASTIC_SCREW_BOSS_KIND, ScrewBoss, build_screw_boss
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.transforms import body_index_for_face


def upper_face(shape, x=0.):
    return next(i for i, face in enumerate(shape.faces())
                if face.normal_at().Z > .9999 and abs(face.center().X - x) < 1e-6)


def boss_feature(graph, **parameters):
    source, source_id = graph.latest_solid, graph.latest_solid_id
    names = graph.body_names[source_id]
    index = upper_face(source)
    target = body_index_for_face(source, index)
    return Feature.create('Screw Boss', PLASTIC_SCREW_BOSS_KIND, dict(
        face={'kind': 'face', 'reference': make_reference(source_id, source, 'face', index, names)},
        target=solid_body_reference(source.solids(), names, target), outer_diameter=8., height=6.,
        offset_u=0., offset_v=0., bore_mode='none',
    ) | parameters, source_id)


def stock_graph():
    base = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': ['plate', 24, 4]})
    below = Feature.create('Unchanged neighbor', 'primitive', {
        'type': 'box', 'dimensions': [7, 7, 2], 'position': [0, 0, -6.],
    }, base.id)
    return FeatureGraph([base, below], {'plate': 20, 'boss_height': 6})


class PlasticScrewBossModelTest(unittest.TestCase):
    def test_exact_blind_and_through_bore_on_an_oblique_face(self):
        base = cad.Box(20, 24, 4)
        tilt = cad.Location((35, -7, 12), (31, -42, 17))
        plate = base.moved(tilt)
        support = base.faces()[upper_face(base)].moved(tilt)
        post = math.pi * 4 ** 2 * 6
        bore_area = math.pi * 1.5 ** 2
        for mode, depth in (('none', 0), ('blind', 8), ('through', 10)):
            with self.subTest(mode=mode):
                result = build_screw_boss(plate, 0, support, ScrewBoss(8, 6, mode, 3, depth, 1.5, -2.))
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume, plate.volume + post - depth * bore_area, places=7)
                faces = [f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]
                self.assertEqual(len(faces), 1 if mode == 'none' else 2)

    def test_rejects_bad_footprint_bad_bottom_and_stationary_collision(self):
        base = cad.Box(20, 24, 4)
        center_hole = base.cut(cad.Cylinder(2, 8))
        for solid, face, spec, message in (
            (base, base.faces()[upper_face(base)], ScrewBoss(20, 6, 'none'), 'footprint'),
            (base, base.faces()[upper_face(base)], ScrewBoss(8, 6, 'blind', 3., 10.), 'solid bottom'),
            (base, base.faces()[upper_face(base)], ScrewBoss(8, 6, 'blind', 8., 4.), 'smaller'),
            (center_hole, center_hole.faces()[upper_face(center_hole)], ScrewBoss(8, 6, 'none'), 'footprint'),
            (cad.Part([base, cad.Box(4, 4, 2).moved(cad.Pos(0, 0, 6))]),
             base.faces()[upper_face(base)], ScrewBoss(8, 6, 'none'), 'another body'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                build_screw_boss(solid, 0, face, spec)

    def test_named_target_stays_stable_and_only_target_is_cut_on_rebuild(self):
        graph = stock_graph()
        parent = graph.latest_solid_id
        neighbor = next(body for body in graph.latest_solid.solids() if body.center().Z < -3)
        item = boss_feature(graph, height='boss_height', bore_mode='through', bore_diameter=3.)
        edit = graph.inserting(len(graph.features), [item])
        self.assertEqual(edit.body_names[edit.latest_solid_id], graph.body_names[parent])
        self.assertTrue(any(body.is_same(neighbor) for body in edit.latest_solid.solids()))
        original = edit.latest_solid.volume
        edit.set_parameters({'plate': 24, 'boss_height': 10})
        self.assertEqual(edit.body_names[edit.latest_solid_id], graph.body_names[parent])
        self.assertAlmostEqual(edit.latest_solid.volume - original, 4 * (24 * 4 + math.pi * (16 - 2.25)), places=7)
        invalid = boss_feature(graph, target=graph.body_names[parent][1])
        if invalid.parameters['target'] == item.parameters['target']:
            invalid = boss_feature(graph, target=graph.body_names[parent][0])
        with self.assertRaisesRegex(RebuildError, 'no longer belongs'):
            graph.inserting(len(graph.features), [invalid])

    def test_v33_detects_live_undo_redo_and_rejects_downgrade(self):
        graph = stock_graph()
        item = boss_feature(graph)
        edit = graph.inserting(len(graph.features), [item])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'boss.fcad'
            for slot in ('feature_graph', 'undo', 'redo'):
                with self.subTest(slot=slot):
                    current = edit if slot == 'feature_graph' else graph
                    history = None if slot == 'feature_graph' else {'undo': [], 'redo': [], slot: [edit.to_data()]}
                    save_snapshot(path, current.latest_solid, [], [], feature_graph=current, graph_history=history)
                    with zipfile.ZipFile(path) as archive:
                        manifest = json.loads(archive.read('manifest.json'))
                        original_files = {name: archive.read(name) for name in archive.namelist()
                                          if name != 'manifest.json'}
                    self.assertEqual(manifest['version'], 33)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(current.to_data(), reopened.to_data())
                    manifest['version'] = 1
                    with zipfile.ZipFile(path, 'w') as archive:
                        for name, value in original_files.items():
                            archive.writestr(name, value)
                        archive.writestr('manifest.json', json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError, 'Invalid Screw Boss data version'):
                        load_snapshot(path)


class PlasticScrewBossDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_scene_pick_in_native_renderer_cancel_apply_undo_and_edit(self):
        scene = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        graph = stock_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        scene.camera_position = [(0, 0, 75), (0, 0, 0), (0, 1, 0)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(22)
        manager.refresh_camera_clipping()
        scene.show(auto_close=False)
        owner = SimpleNamespace(action_manager=manager, window=QtWidgets.QMainWindow(),
                                plotter=QtWidgets.QWidget(), report_status=self.fail)
        self.addCleanup(owner.window.close)

        # The same operation seam used by LayoutManager: a locked viewport
        # routes mouse selections to the dialog; only Accept installs a graph.
        def show(dialog, title):
            owner.dialog = dialog
            self.assertEqual(title, 'Screw Boss')
            self.addCleanup(dialog.close)
            manager.operation_scene_click = dialog.scene_click
            manager.interaction_locked = True

            def finish(result):
                manager.interaction_locked = False
                manager.operation_scene_click = None
                if result == QtWidgets.QDialog.Accepted and dialog.candidate is not None:
                    self.assertIs(manager.parametric_graph, dialog.graph)
                    manager.install_parametric_graph(dialog.candidate)

            dialog.finished.connect(finish)
        owner.show_scene_operation = show
        from UI.model.plastic_boss_presets import encode_presets

        owner.settings = SimpleNamespace(value=lambda *_args, **_kwargs: encode_presets([
            {'name': 'Deep pilot', 'bore_mode': 'blind', 'outer_diameter': 8., 'height': 9.,
             'bore_diameter': 3., 'bore_depth': 4.}
        ]))


        def pick(point):
            view = scene.renderer
            view.SetWorldPoint(*point, 1.)
            view.WorldToDisplay()
            x, y = view.GetDisplayPoint()[:2]
            scene.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_click()

        open_screw_boss(owner)
        dialog = owner.dialog
        self.assertTrue(dialog.picking_geometry)
        pick((2., 1., 2.))
        self.assertFalse(dialog.picking_geometry)
        self.assertIsNotNone(dialog.result_shape)
        self.assertIn('extrude_preview', scene.actors)
        self.assertIs(manager.parametric_graph, graph)
        self.assertAlmostEqual(dialog.controls['offset_u'].value(), -2., delta=.12)
        self.assertAlmostEqual(dialog.controls['offset_v'].value(), -1., delta=.12)
        dialog.preset.setCurrentIndex(1)
        self.assertEqual(dialog.bore.currentData(), 'blind')
        self.assertEqual(dialog.controls['height'].value(), 9.)
        self.assertAlmostEqual(dialog.controls['offset_v'].value(), -1., delta=.12)
        self.assertIs(manager.parametric_graph, graph)
        cancel = dialog.buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        QtTest.QTest.mouseClick(cancel, QtCore.Qt.LeftButton)
        self.assertNotIn('extrude_preview', scene.actors)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertIs(manager.parametric_graph, graph)

        open_screw_boss(owner)
        dialog = owner.dialog
        pick((0., 0., 2.))
        dialog.bore.setCurrentIndex(dialog.bore.findData('through'))
        self.assertTrue(dialog.controls['height'].apply_input('boss_height'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape)
        self.assertNotIn('bore_depth', dialog.feature_parameters())
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        QtTest.QTest.mouseClick(ok, QtCore.Qt.LeftButton)
        changed = manager.parametric_graph
        feature = changed.features[-1]
        self.assertEqual(feature.kind, PLASTIC_SCREW_BOSS_KIND)
        self.assertEqual(feature.parameters['height'], 'boss_height')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        open_screw_boss(owner, editing=manager.parametric_graph.features[-1])
        editing = owner.dialog
        self.assertTrue(ScrewBossDialog.can_edit(manager.parametric_graph, feature))
        self.assertFalse(editing.face_button.isEnabled())
        self.assertFalse(hasattr(editing, 'preset'))
        self.assertEqual(editing.controls['height'].stored_expression(), 'boss_height')
        editing.controls['outer_diameter'].setValue(2.)
        editing.update_preview()
        self.assertIsNone(editing.candidate)
        self.assertNotIn('extrude_preview', scene.actors)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        editing.controls['outer_diameter'].setValue(10.)
        editing.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertAlmostEqual(manager.parametric_graph.features[-1].parameters['outer_diameter'], 10.)
