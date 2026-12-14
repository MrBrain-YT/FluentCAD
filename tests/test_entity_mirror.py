"""Reflected topology, dependent typed datum references, and snapshot gates."""
from dataclasses import replace
from math import pi
import unittest

import build123d as cad

from UI.model.entity_mirror import CONSTRUCTION_MIRROR, MATERIAL_MIRROR, construction_mirror_graph, mirror_child_id
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.native_face_pattern import prepare_face_pattern
from UI.model.ordered_feature_pattern import review_sequence
from test_native_face_pattern import cylinder_faces
from test_ordered_feature_pattern import fixture, inside


def point(name, xyz):
    return Feature.create(name, 'datum_point', {'method': 'point', 'references': [
        {'kind': 'coordinates', 'point': list(xyz)}]})


def operations(graph, steps, support=None, *, offset=0.):
    changes = review_sequence(graph.features, [step.id for step in steps], graph.results, graph.body_names)
    return Feature.create('Mirror operations', MATERIAL_MIRROR, {
        'selection': 'features', 'target': changes[0].solid_name, 'steps': [item.record() for item in changes],
        'support': support or {'kind': 'world', 'plane': 'YZ'}, 'offset': offset,
    }, graph.latest_solid_id)


class EntityMirrorTest(unittest.TestCase):
    def assertVector(self, vector, expected):
        self.assertLess((vector - cad.Vector(expected)).length, 1.e-9)

    def test_true_reflection_plane_axis_point_and_stable_sketch(self):
        support = Feature.create('Mirror reference', 'datum_plane',
                                 {'origin': ['mirror_x', 0., 0.], 'normal': [1., 0., 0.]})
        plane = Feature.create('Seed plane', 'datum_plane',
                               {'origin': [7., 2., 3.], 'normal': [1., 0., 1.], 'x_dir': [0., 1., 0.]})
        a, b = point('A', (7., 4., 1.)), point('B', (10., 4., 1.))
        axis = Feature.create('Seed axis', 'datum_axis', {'method': 'two_points', 'references': [
            {'kind': 'datum_point', 'feature_id': a.id}, {'kind': 'datum_point', 'feature_id': b.id}]})
        graph = FeatureGraph([support, plane, a, b, axis], {'mirror_x': 2.})
        mirrored = Feature.create('Mirror datums', CONSTRUCTION_MIRROR, {'seeds': [plane.id, a.id, axis.id],
                                  'support': {'kind': 'plane', 'feature_id': support.id}, 'offset': 1.})
        next_graph = construction_mirror_graph(graph, mirrored)
        pid, aid, xid = [mirror_child_id(mirrored.id, source.id) for source in (plane, a, axis)]
        copied_plane, copied_point, copied_axis = (next_graph.results[key] for key in (pid, aid, xid))
        self.assertEqual(next_graph.feature_step(pid).kind, 'datum_plane')
        self.assertEqual(next_graph.feature_step(aid).kind, 'datum_point')
        self.assertEqual(next_graph.feature_step(xid).kind, 'datum_axis')
        self.assertVector(copied_plane.origin, (-1., 2., 3.))
        self.assertVector(copied_plane.x_dir, (0., 1., 0.))
        self.assertVector(copied_plane.z_dir, (-2**-.5, 0., 2**-.5))
        self.assertVector(copied_plane.x_dir.cross(copied_plane.y_dir), copied_plane.z_dir)
        self.assertVector(copied_point, (-1., 4., 1.))
        self.assertVector(copied_axis.direction, (-1., 0., 0.))
        sketch = Feature.create('Sketch on mirror', 'rectangle_sketch', {'width': 2., 'height': 4.}, pid)
        next_graph = next_graph.inserting(len(next_graph.features), [sketch])
        restored = FeatureGraph.from_data(next_graph.to_data())
        restored.set_parameters({'mirror_x': 4.})
        self.assertVector(restored.results[sketch.id].center(), (3., 2., 3.))
        self.assertEqual(feature_dependencies(mirrored), {plane.id, a.id, axis.id, support.id})

        edited = construction_mirror_graph(restored, replace(mirrored,
                                           parameters={**mirrored.parameters, 'seeds': [a.id, axis.id]}))
        self.assertIn(pid, edited.blocked)
        self.assertIn(sketch.id, edited.blocked)
        self.assertEqual(edited.feature_step(pid).id, pid)
        self.assertIn(sketch.id, construction_mirror_graph(edited, mirrored).results)
        self.assertIn(sketch.id, restored.with_suppression([support.id], True).blocked)

    def test_local_feature_mirror_repeats_selected_steps_but_not_notch(self):
        graph, _, boss, _, bore, _ = fixture()
        step = operations(graph, [bore, boss])
        applied = graph.inserting(len(graph.features), [step])
        target, other = applied.latest_solid.solids()
        self.assertTrue(other.is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(applied.body_names[step.id], graph.body_names[graph.latest_solid_id])
        self.assertAlmostEqual(applied.latest_solid.volume - graph.latest_solid.volume,
                               (3.**2 * 4. - 1.25**2 * 7.) * pi, places=7)
        self.assertTrue(inside(target, 14.2, 0., 7.))
        self.assertFalse(inside(target, 12., 0., 7.))
        self.assertFalse(inside(target, -7., 5., 3.))
        self.assertTrue(inside(target, 7., 5., 3.))
        self.assertIn(step.id, applied.with_suppression([boss.id], True).blocked)
        with self.assertRaisesRegex(RebuildError, 'overlaps the original'):
            applied.replacing(replace(step, parameters={**step.parameters, 'offset': -12.}))
        self.assertTrue(inside(applied.latest_solid.solids()[0], 14.2, 0., 7.))

    def test_whole_body_new_and_join_keep_reviewed_identity_and_ignore_neighbor(self):
        from UI.model.entity_mirror import mirrored_body_name

        left = Feature.create('Half', 'primitive', {'type': 'box', 'dimensions': [4., 8., 2.],
                              'position': [-2., 0., 0.]})
        other = Feature.create('Unrelated', 'primitive', {'type': 'box', 'dimensions': [1., 1., 1.],
                               'position': [0., 12., 0.]}, left.id)
        graph = FeatureGraph([left, other])
        source = graph.latest_solid
        target, neighbor = graph.body_names[other.id]
        mirror = Feature.create('Mirror bodies', MATERIAL_MIRROR, {'selection': 'bodies', 'bodies': [target],
                                'support': {'kind': 'world', 'plane': 'YZ'}, 'offset': 0.,
                                'operation': 'new_body'}, other.id)
        separate = graph.inserting(2, [mirror])
        names = separate.body_names[mirror.id]
        expected = mirrored_body_name(mirror.id, target)
        self.assertEqual(names, (target, neighbor, expected))
        first, unaffected, copy = separate.latest_solid.solids()
        self.assertTrue(first.is_same(source.solids()[0]))
        self.assertTrue(unaffected.is_same(source.solids()[1]))
        self.assertVector(copy.center(), (2., 0., 0.))
        self.assertEqual(FeatureGraph.from_data(separate.to_data()).body_names[mirror.id], names)

        joined = separate.replacing(replace(mirror, parameters={**mirror.parameters, 'operation': 'join'}))
        first, unaffected = joined.latest_solid.solids()
        self.assertTrue(unaffected.is_same(source.solids()[1]))
        self.assertEqual(joined.body_names[mirror.id], (target, neighbor))
        self.assertEqual(joined.reviewed_touched[mirror.id], (target,))
        self.assertAlmostEqual(first.volume, 128.)
        self.assertTrue(inside(first, -2., 0., 0.))
        self.assertTrue(inside(first, 2., 0., 0.))

        with self.assertRaisesRegex(RebuildError, 'join only its source'):
            joined.replacing(replace(mirror, parameters={**mirror.parameters, 'operation': 'join', 'offset': 4.}))
        with self.assertRaisesRegex(RebuildError, 'overlaps another body'):
            separate.replacing(replace(mirror, parameters={**mirror.parameters, 'offset': -1.}))

    def test_feature_mirror_rejects_buried_copy_even_when_full_cut_volume_fits(self):
        stock = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [40., 24., 8.]})
        bore = Feature.create('Blind hole', 'primitive', {'type': 'cylinder', 'dimensions': [2., 6.],
                              'position': [-9., 0., 4.], 'operation': 'cut'}, stock.id)
        cover = Feature.create('Cover over mirrored station', 'primitive', {
            'type': 'box', 'dimensions': [8., 8., 4.], 'position': [9., 0., 5.], 'operation': 'join',
        }, bore.id)
        graph = FeatureGraph([stock, bore, cover])
        step = operations(graph, [bore])
        with self.assertRaisesRegex(RebuildError, 'mirrored opening or contact is not completely supported'):
            graph.inserting(3, [step])
        self.assertTrue(inside(graph.latest_solid, 9., 0., 5.))

    def test_v56_snapshot_preserves_mirror_and_rejects_downgrade(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, _, boss, _, bore, _ = fixture()
        step = operations(graph, [boss, bore])
        result = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'reflected.fcad'
            for current, redo in ((result, []), (graph, [result.to_data()])):
                save_snapshot(filename, current.latest_solid, [], [], feature_graph=current,
                              graph_history={'undo': [], 'redo': redo})
                with ZipFile(filename) as archive:
                    contents = {key: archive.read(key) for key in archive.namelist()}
                manifest = json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'], 56)
                restored, history = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)[-2:]
                self.assertEqual(restored.to_data(), current.to_data())
                self.assertEqual(history['redo'], redo)
                manifest['version'] = 55
                contents['manifest.json'] = json.dumps(manifest)
                with ZipFile(filename, 'w') as archive:
                    for key, data in contents.items():
                        archive.writestr(key, data)
                with self.assertRaisesRegex(ValueError, 'native Mirror data version'):
                    load_snapshot(filename)

    def test_exact_local_face_mirror_keeps_unselected_cut_and_native_blind_floor(self):
        plate = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [48., 34., 8.]})
        blind = Feature.create('Blind hole', 'primitive', {'type': 'cylinder', 'dimensions': [2., 6.],
                               'position': [-8., 0., 4.], 'operation': 'cut'}, plate.id)
        other = Feature.create('Other cut', 'primitive', {'type': 'cylinder', 'dimensions': [1., 12.],
                               'position': [-8., 9., 0.], 'operation': 'cut'}, blind.id)
        graph = FeatureGraph([plate, blind, other])
        source = graph.latest_solid
        names = graph.body_names[other.id]
        indices = [i for i in cylinder_faces(source, -8., top=(1.,))
                   if abs(source.faces()[i].bounding_box().center().Y) < 1.e-8]
        seed = prepare_face_pattern(source, indices)
        step = Feature.create('Mirror selected faces', MATERIAL_MIRROR, {
            'selection': 'faces', 'target': names[0], 'seed_operation': seed.operation,
            'seed_regions': len(seed.material), 'seed_faces': [make_reference(other.id, source, 'face', i, names,
                body_frame=True) for i in indices], 'support': {'kind': 'world', 'plane': 'YZ'}, 'offset': 0.,
        }, other.id)
        applied = graph.inserting(3, [step])
        final = applied.latest_solid
        self.assertAlmostEqual(source.volume - final.volume, 12. * pi, places=7)
        self.assertFalse(inside(final, 8., 0., 2.))
        self.assertTrue(inside(final, 8., 0., .5))
        self.assertTrue(inside(final, 8., 9., 0.))
        self.assertFalse(inside(final, -8., 9., 0.))
        with self.assertRaisesRegex(RebuildError, 'complete support'):
            applied.replacing(replace(step, parameters={**step.parameters, 'offset': 20.}))

    def test_mirror_support_is_exact_named_body_face(self):
        stock = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [20., 12., 8.]})
        seed = point('Off face', (6., 3., 1.))
        graph = FeatureGraph([stock, seed])
        shape = graph.latest_solid
        idx = next(i for i, face in enumerate(shape.faces()) if face.normal_at().X > .99)
        ref = make_reference(stock.id, shape, 'face', idx, graph.body_names[stock.id], body_frame=True)
        mirror = Feature.create('Mirror about box side', CONSTRUCTION_MIRROR, {'seeds': [seed.id],
                                'support': {'kind': 'face', 'reference': ref}, 'offset': 0.})
        candidate = construction_mirror_graph(graph, mirror)
        identity = mirror_child_id(mirror.id, seed.id)
        self.assertVector(candidate.results[identity], (14., 3., 1.))
        self.assertIn(identity, candidate.with_suppression([stock.id], True).blocked)
        self.assertIs(candidate.latest_solid, shape)


class EntityMirrorViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        from test_fusion_fillet_flow import FusionModifyFlowTest
        FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        if self.owner.active_operation_dialog is not None:
            self.owner.active_operation_dialog.reject()

    def open(self):
        self.owner.command_actions['entity_mirror'].trigger()
        dialog = self.owner.active_operation_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.kind, 'entity_mirror')
        return dialog

    def test_select_real_planar_face_for_construction_mirror_and_reopen(self):
        from PySide6 import QtCore
        from UI.main.model_browser import ModelBrowser

        manager = self.owner.action_manager
        source = manager.parametric_graph.features[0]
        seed = point('Seed point', (2., 1., 0.))
        graph = FeatureGraph([source, seed], {'plane_shift': 2.})
        manager.install_parametric_graph(graph, reset_history=True)
        manager.set_datum_plane_visible(seed.id, True)
        plotter = manager.plotter
        camera = plotter.camera
        camera.position = (50., 0., 0.)
        camera.focal_point = (0., 0., 0.)
        camera.up = (0., 0., 1.)
        camera.parallel_projection = True
        camera.parallel_scale = 10.
        plotter.show(auto_close=False)
        dialog = self.open()
        dialog.object_type.setCurrentIndex(dialog.object_type.findData('construction'))
        dialog.datums.item(0).setCheckState(QtCore.Qt.Checked)
        dialog.support.setCurrentIndex(dialog.support.findData('face'))
        renderer = plotter.renderer
        renderer.SetWorldPoint(5., 0., 0., 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager.operation_scene_click()
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        projected = dialog.live
        self.assertEqual(projected.parameters['support']['reference']['feature_id'], source.id)
        self.assertTrue(all(not plotter.actors[name].GetPickable() for name in dialog.overlay))
        identity = mirror_child_id(projected.id, seed.id)
        dialog.ok.click()
        result = manager.parametric_graph
        self.assertEqual(tuple(result.results[identity]), (8., 1., 0.))
        self.assertTrue(plotter.actors[manager.datum_actor_name(identity)].GetPickable())
        browser = ModelBrowser(self.owner.window)
        browser.manager = manager
        browser._refresh_geometry(manager)
        self.assertEqual(browser.object_rows['datum', identity].parent().text(0), projected.name)
        edit = self.owner.timeline_feature_editor(result.feature_step(identity), result)
        dialog = edit()
        self.assertEqual(dialog.support.currentData(), 'face')
        self.assertTrue(dialog.offset.apply_input('plane_shift'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.ok.click()
        self.assertEqual(tuple(manager.parametric_graph.results[identity]), (12., 1., 0.))
        self.assertEqual(manager.parametric_graph.feature_step(projected.id).parameters['offset'], 'plane_shift')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[identity]), (8., 1., 0.))
        self.assertTrue(manager.redo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[identity]), (12., 1., 0.))
        self.owner.report_status.assert_not_called()

    def test_reviewed_feature_preview_cancel_then_apply_from_real_ribbon(self):
        from PySide6 import QtCore

        graph, _, boss, notch, bore, _ = fixture()
        manager = self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        plotter = manager.plotter
        plotter.show(auto_close=False)

        def open_draft():
            dialog = self.open()
            dialog.object_type.setCurrentIndex(dialog.object_type.findData('features'))
            for index in range(dialog.operations.count()):
                row = dialog.operations.item(index)
                if row.data(QtCore.Qt.UserRole) in (boss.id, bore.id):
                    row.setCheckState(QtCore.Qt.Checked)
            dialog.refresh()
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertEqual(len(dialog.overlay), 2)
            self.assertIs(manager.parametric_graph, graph)
            return dialog

        preview = open_draft()
        names = tuple(preview.overlay)
        preview.reject()
        self.assertIsNone(self.owner.active_operation_dialog)
        self.assertTrue(all(name not in plotter.actors for name in names))
        self.assertFalse(manager.graph_undo)
        dialog = open_draft()
        dialog.ok.click()
        result = manager.parametric_graph
        saved = result.features[-1]
        self.assertEqual([item['step_id'] for item in saved.parameters['steps']], [boss.id, bore.id])
        self.assertNotIn(notch.id, [item['step_id'] for item in saved.parameters['steps']])
        self.assertTrue(inside(manager.current_part.solids()[0], 14.2, 0., 7.))
        self.assertFalse(inside(manager.current_part.solids()[0], 12., 0., 7.))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertIsNone(manager.operation_scene_click)
        self.owner.report_status.assert_not_called()

    def test_body_join_new_body_switch_keeps_legacy_mirror_action(self):
        source = Feature.create('Half', 'primitive', {'type': 'box', 'dimensions': [4., 8., 2.],
                                'position': [-2., 0., 0.]})
        manager = self.owner.action_manager
        graph = FeatureGraph([source])
        manager.install_parametric_graph(graph, reset_history=True)
        self.assertIn('mirror', self.owner.command_actions)
        dialog = self.open()
        self.assertEqual(dialog.object_type.currentData(), 'bodies')
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(len(dialog.live.parameters['bodies']), 1)
        dialog.body_operation.setCurrentIndex(dialog.body_operation.findData('join'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.ok.click()
        merged = manager.parametric_graph
        self.assertEqual(merged.features[-1].parameters['operation'], 'join')
        self.assertEqual(len(merged.latest_solid.solids()), 1)
        self.assertAlmostEqual(merged.latest_solid.volume, 128.)
        dialog = self.owner.timeline_feature_editor(merged.features[-1], merged)()
        dialog.body_operation.setCurrentIndex(dialog.body_operation.findData('new_body'))
        dialog.refresh()
        dialog.ok.click()
        self.assertEqual(len(manager.parametric_graph.latest_solid.solids()), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.latest_solid.solids()), 1)


if __name__ == '__main__':
    unittest.main()
