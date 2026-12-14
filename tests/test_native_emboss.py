"""Planar and wrapped emboss/deboss with checked native topology."""

from dataclasses import replace
from math import pi
import unittest

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.native_emboss import FIELD, _measure, rebuild_emboss, review_support


def sketch_on_plane(normal, x_dir, origin, *, round_region=False):
    datum = Feature.create('Sketch plane', 'datum_plane', {'normal': normal, 'x_dir': x_dir, 'origin': origin})
    if round_region:
        points = {'a': [0., 0.], 'b': [0., 0.]}
        entities = [{'type': 'circle', 'center': 'a', 'radius': 3.},
                    {'type': 'circle', 'center': 'b', 'radius': 1.}]
    else:
        points = {'a': [-3., -2.5], 'b': [3., -2.5], 'c': [3., 2.5], 'd': [-3., 2.5]}
        entities = [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]
    return datum, Feature.create('Relief profile', 'planar_sketch', {'points': points, 'entities': entities}, datum.id)


def fixture(*, cylinder=False, round_region=False, neighbor=False):
    if cylinder:
        plane, sketch = sketch_on_plane([1., 0., 0.], [0., 1., 0.], [10., 0., 0.], round_region=round_region)
        args = {'type': 'cylinder', 'dimensions': [10., 30.]}
    else:
        plane, sketch = sketch_on_plane([0., 0., 1.], [1., 0., 0.], [0., 0., 4.], round_region=round_region)
        args = {'type': 'box', 'dimensions': [22., 18., 8.]}
    stock = Feature.create('Stock', 'primitive', args)
    features = [plane, sketch, stock]
    if neighbor:
        features.append(Feature.create('Unrelated body', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.],
                                       'position': [40., 0., 0.]}, stock.id))
    graph = FeatureGraph(features, {'relief_depth': 1., 'placement': 0.})
    return graph, sketch, stock


def feature(graph, sketch, *, cylinder=False, depth='relief_depth', flip=False, tangent=False, u=0., v=0., angle=0.,
            face_index=None):
    stock = graph.latest_solid
    source = graph.latest_solid_id
    faces = tuple(stock.faces())
    if face_index is None:
        face_index = next(i for i, face in enumerate(faces)
                          if (face.geom_type == cad.GeomType.CYLINDER if cylinder
                              else face.geom_type == cad.GeomType.PLANE and face.normal_at().Z > .999
                              and abs(face.center().X) < 20.))
    target, support, chain = review_support(stock, source, graph.body_names[source], face_index, tangent)
    model = graph.results[sketch.id]
    index = max(range(len(model.profiles)), key=lambda i: _measure(model.profiles[i]))
    return Feature.create('Native Emboss', 'emboss', {FIELD: {
        'profiles': [{'sketch_id': sketch.id, 'profile_key': model.profile_keys[index]}],
        'target': target, 'support': support, 'chain': chain, 'tangent_chain': tangent, 'flip_normal': flip,
        'depth': depth, 'u': u, 'v': v, 'angle': angle,
    }}, source)


def inside(shape, *point):
    return shape.is_inside(point, tolerance=1.e-7)


class NativeEmbossTest(unittest.TestCase):
    def test_planar_raised_and_recessed_preserve_hole_neighbor_and_dependency(self):
        graph, sketch, _ = fixture(round_region=True, neighbor=True)
        step = feature(graph, sketch, u='placement')
        result = graph.inserting(len(graph.features), [step])
        stock, adjacent = result.latest_solid.solids()
        self.assertTrue(adjacent.is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(result.body_names[step.id], graph.body_names[graph.latest_solid_id])
        self.assertAlmostEqual(_measure(stock, volume=True) - _measure(graph.latest_solid.solids()[0], volume=True),
                               pi * 8., places=6)
        self.assertTrue(inside(stock, 2., 0., 4.5))
        self.assertFalse(inside(stock, 0., 0., 4.5))
        self.assertEqual(feature_dependencies(step), {sketch.id, graph.latest_solid_id})
        from UI.model.sketch_association_edit import dependent_profile_selections
        self.assertEqual(list(dependent_profile_selections(result, sketch.id)),
                         [(step, step.parameters[FIELD]['profiles'][0])])
        carver = FeatureGraph.from_data(result.to_data())
        carver.set_parameters({'relief_depth': -2., 'placement': 3.})
        stock = carver.latest_solid.solids()[0]
        self.assertFalse(inside(stock, 5., 0., 3.))
        self.assertTrue(inside(stock, 3., 0., 3.))
        self.assertTrue(inside(stock, 5., 0., 1.5))
        self.assertIn(step.id, carver.with_suppression([sketch.id], True).blocked)

    def test_cylindrical_wrap_preserves_arc_length_hole_and_radial_depth(self):
        graph, sketch, _ = fixture(cylinder=True, round_region=True, neighbor=True)
        original = graph.latest_solid.solids()[0]
        step = feature(graph, sketch, cylinder=True)
        result = graph.inserting(len(graph.features), [step])
        stock, adjacent = result.latest_solid.solids()
        self.assertTrue(adjacent.is_same(graph.latest_solid.solids()[1]))
        self.assertAlmostEqual(_measure(stock, volume=True) - _measure(original, volume=True), 8. * pi * 1.05, places=4)
        self.assertFalse(inside(stock, 10.5, 0., 0.))  # inner loop stays open
        self.assertTrue(inside(stock, 10.5, 0., 2.))
        radii = [cad.Vector(face.radius, 0, 0).length for face in stock.faces()
                 if face.geom_type == cad.GeomType.CYLINDER and face.radius is not None]
        self.assertTrue(any(abs(radius - 11.) < 1.e-8 for radius in radii))
        reopened = FeatureGraph.from_data(result.to_data())
        reopened.set_parameters({'relief_depth': -1., 'placement': 0.})
        carved = reopened.latest_solid.solids()[0]
        self.assertAlmostEqual(_measure(original, volume=True) - _measure(carved, volume=True), 8. * pi * .95, places=4)
        self.assertTrue(inside(carved, 9.5, 0., 0.))
        self.assertFalse(inside(carved, 9.5, 0., 2.))

    def test_inside_bore_wrap_uses_material_normal_for_both_effects(self):
        from UI.model.legacy_conversion import encode_body

        outer = cad.Cylinder(10., 30.)
        tube = outer.cut(cad.Cylinder(6., 32.))
        plane, sketch = sketch_on_plane([1., 0., 0.], [0., 1., 0.], [6., 0., 0.])
        body = Feature.create('Tube', 'frozen_body', {'brep': encode_body(tube)})
        graph = FeatureGraph([plane, sketch, body])
        index = next(i for i, face in enumerate(graph.latest_solid.faces())
                     if face.geom_type == cad.GeomType.CYLINDER and abs(face.radius - 6.) < 1.e-8)
        raised = feature(graph, sketch, cylinder=True, depth=1., face_index=index)
        molded = graph.inserting(3, [raised])
        self.assertAlmostEqual(_measure(molded.latest_solid, volume=True) - _measure(graph.latest_solid, volume=True),
                               30. * (1. - 1. / 12.), places=4)
        self.assertTrue(inside(molded.latest_solid, 5.5, 0., 0.))
        recessed = molded.replacing(replace(raised, parameters={FIELD: {**raised.parameters[FIELD], 'depth': -1.}}))
        self.assertAlmostEqual(_measure(graph.latest_solid, volume=True) - _measure(recessed.latest_solid, volume=True),
                               30. * (1. + 1. / 12.), places=4)
        self.assertFalse(inside(recessed.latest_solid, 6.5, 0., 0.))
        self.assertTrue(inside(recessed.latest_solid, 7.5, 0., 0.))

    def test_cylindrical_flip_reaches_opposite_side_and_alignment_is_length(self):
        import math

        graph, sketch, _ = fixture(cylinder=True)
        step = feature(graph, sketch, cylinder=True, flip=True, u=10. * pi / 2., v=5., angle=90.)
        final = graph.inserting(len(graph.features), [step]).latest_solid
        self.assertTrue(inside(final, 0., -10.5, 5.))
        self.assertFalse(inside(final, 0., 10.5, 5.))
        self.assertFalse(inside(final, 0., -10.5, 0.))
        native = rebuild_emboss(graph.latest_solid, graph.latest_solid_id, step.parameters[FIELD],
                                graph.results, graph.body_names[graph.latest_solid_id],
                                lambda value: graph.values_for().get(value, value))
        self.assertAlmostEqual(_measure(native.patches[0]), 30., places=7)
        self.assertTrue(math.isclose(native.patches[0].bounding_box().center().Z, 5., abs_tol=1.e-7))

    def test_reviewed_tangent_chain_crosses_real_split_of_same_planar_or_cylindrical_support(self):
        from OCP.BRepFeat import BRepFeat_SplitShape
        from UI.model.legacy_conversion import encode_body

        for cylinder in (False, True):
            with self.subTest(cylinder=cylinder):
                graph, sketch, _ = fixture(cylinder=cylinder)
                source = graph.latest_solid
                face = next(f for f in source.faces() if (f.geom_type == cad.GeomType.CYLINDER if cylinder
                                                         else f.geom_type == cad.GeomType.PLANE and f.normal_at().Z > .99))
                ends = ((-10., 0., -15.), (-10., 0., 15.)) if cylinder else ((0., -9., 4.), (0., 9., 4.))
                seam = cad.Edge.make_line(*ends)
                split = BRepFeat_SplitShape(source.wrapped)
                split.Add(seam.wrapped, face.wrapped)
                split.Build()
                self.assertTrue(split.IsDone())
                stock = Feature.create('Split support', 'frozen_body', {'brep': encode_body(cad.Part(split.Shape()))})
                graph = FeatureGraph([*graph.features[:2], stock], graph.parameters)
                independent = feature(graph, sketch, cylinder=cylinder)
                with self.assertRaisesRegex(RebuildError, 'entire profile'):
                    graph.inserting(len(graph.features), [independent])
                linked = feature(graph, sketch, cylinder=cylinder, tangent=True)
                self.assertEqual(len(linked.parameters[FIELD]['chain']), 1)
                result = graph.inserting(len(graph.features), [linked])
                self.assertAlmostEqual(_measure(result.latest_solid, volume=True) - _measure(graph.latest_solid, volume=True),
                                       31.5 if cylinder else 30., places=4)
                stale = replace(linked, parameters={FIELD: {**linked.parameters[FIELD], 'chain': []}})
                with self.assertRaisesRegex(RebuildError, 'tangent support changed'):
                    result.replacing(stale)

    def test_emboss_toggle_moves_only_its_pin_and_does_not_restore_it_after_unpin(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6 import QtCore
        from UI.main.ribbon_group import migrate_ribbon_command_pin

        old, new = 'toolbar/solid/modify', 'toolbar/solid/create'
        with TemporaryDirectory() as folder:
            settings = QtCore.QSettings(str(Path(folder) / 'ribbon.ini'), QtCore.QSettings.IniFormat)
            settings.setValue(old, ['fillet', 'emboss', 'mirror'])
            settings.setValue(new, ['sketch'])
            migrate_ribbon_command_pin(settings, 'emboss', old, new, ('extrude',))
            self.assertEqual(settings.value(old), ['fillet', 'mirror'])
            self.assertEqual(settings.value(new), ['sketch', 'emboss'])
            settings.setValue(old, ['emboss'])
            settings.setValue(new, ['sketch'])
            migrate_ribbon_command_pin(settings, 'emboss', old, new, ('extrude',))
            self.assertEqual(list(settings.value(new)), ['sketch'])

    def test_native_relief_rejects_touching_unrelated_body_and_keeps_scope(self):
        graph, sketch, _ = fixture()
        above = Feature.create('Neighbor over stock', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.],
                               'position': [0., 0., 7.]}, graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [above])
        result = graph.inserting(len(graph.features), [feature(graph, sketch, depth=1.)])
        self.assertTrue(result.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        with self.assertRaisesRegex(RebuildError, 'unrelated body'):
            graph.inserting(len(graph.features), [feature(graph, sketch, depth=2.)])

    def test_v57_snapshot_in_current_and_redo_history_keeps_legacy_openable(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, sketch, _ = fixture()
        step = feature(graph, sketch)
        result = graph.inserting(3, [step])
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'relief.fcad'
            for current, redo in ((result, []), (graph, [result.to_data()])):
                save_snapshot(filename, current.latest_solid, [], [], feature_graph=current,
                              graph_history={'undo': [], 'redo': redo})
                with ZipFile(filename) as archive:
                    contents = {key: archive.read(key) for key in archive.namelist()}
                manifest = json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'], 57)
                restored, history = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)[-2:]
                self.assertEqual(restored.to_data(), current.to_data())
                self.assertEqual(history['redo'], redo)
                manifest['version'] = 56
                contents['manifest.json'] = json.dumps(manifest)
                with ZipFile(filename, 'w') as archive:
                    for key, data in contents.items():
                        archive.writestr(key, data)
                with self.assertRaisesRegex(ValueError, 'native Emboss data version'):
                    load_snapshot(filename)

            spec = step.parameters[FIELD]
            older = replace(step, parameters={'faces': [{'kind': 'face', 'reference': spec['support']}], 'profiles': spec['profiles'],
                                              'depth': 1., 'u': 0., 'v': 0., 'angle': 0.})
            old_graph = graph.inserting(3, [older])
            save_snapshot(filename, old_graph.latest_solid, [], [], feature_graph=old_graph)
            read = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(read.to_data(), old_graph.to_data())
            self.assertNotIn(FIELD, read.features[-1].parameters)

    def test_rejects_support_overrun_and_recess_breakthrough_transactionally(self):
        graph, sketch, _ = fixture()
        for args, message in (({'u': 10.}, 'entire profile'), ({'depth': -9.}, 'break through'),
                              ({'depth': 0.}, 'non-zero')):
            with self.subTest(args=args), self.assertRaisesRegex(RebuildError, message):
                graph.inserting(len(graph.features), [feature(graph, sketch, **args)])
        curved, curved_sketch, _ = fixture(cylinder=True)
        for args, message in (({'v': 14.}, 'entire profile'), ({'depth': -10.}, 'cylindrical radius')):
            with self.subTest(args=args), self.assertRaisesRegex(RebuildError, message):
                curved.inserting(len(curved.features), [feature(curved, curved_sketch, cylinder=True, **args)])
        self.assertEqual(len(graph.features), 3)



class NativeEmbossViewportTest(unittest.TestCase):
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

    def test_create_ribbon_viewport_picks_preview_cancel_apply_and_edit_effect(self):
        from UI.main.ribbon_group import RibbonGroup

        graph, sketch, _ = fixture(cylinder=True, round_region=True)
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        ribbon = owner.tool_tabs_widgets['solid']
        groups = {item.settings_key: item for item in ribbon.findChildren(RibbonGroup)}
        self.assertIs(groups['toolbar/solid/create'].commands['emboss'], owner.command_actions['emboss'])
        self.assertNotIn('emboss', groups['toolbar/solid/modify'].commands)
        plotter = manager.plotter
        camera = plotter.camera
        camera.position = (50., 0., 0.)
        camera.focal_point = (0., 0., 0.)
        camera.up = (0., 0., 1.)
        camera.parallel_projection = True
        camera.parallel_scale = 14.
        plotter.show(auto_close=False)
        camera_before = plotter.camera_position

        def click(point):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager.operation_scene_click()

        def begin():
            owner.command_actions['emboss'].trigger()
            dialog = owner.active_operation_dialog
            self.assertIsNotNone(dialog)
            self.assertFalse(dialog.ok.isEnabled())
            dialog.profile_picker.button.click()
            click((10., 0., 2.))
            self.assertEqual(len(dialog.selected), 1)
            dialog.face_picker.button.click()
            click((10., 0., 2.))
            dialog.refresh()
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertTrue(dialog.operation_handle_available())
            self.assertIsNotNone(dialog.handle)
            self.assertEqual(len(dialog.handle.handles), 4)
            self.assertAlmostEqual(sum(x*x for x in dialog.operation_handle_frame('depth')[1]), 1.)
            self.assertEqual(len(dialog.overlay), 2)
            self.assertTrue(all(not plotter.actors[name].GetPickable() for name in dialog.overlay))
            self.assertEqual(plotter.camera_position, camera_before)
            self.assertIs(manager.parametric_graph, graph)
            return dialog

        preview = begin()
        artifacts = tuple(preview.overlay)
        preview.reject()
        self.assertTrue(all(name not in plotter.actors for name in artifacts))
        self.assertFalse(manager.graph_undo)
        applied = begin()
        self.assertTrue(applied.fields['depth'].apply_input('relief_depth'))
        applied.refresh()
        self.assertTrue(applied.ok.isEnabled(), applied.message.text())
        applied.ok.click()
        result = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 1)
        saved = result.features[-1]
        self.assertEqual(saved.parameters[FIELD]['profiles'][0]['sketch_id'], sketch.id)
        self.assertEqual(saved.parameters[FIELD]['depth'], 'relief_depth')
        self.assertTrue(inside(result.latest_solid, 10.5, 0., 2.))

        panel = owner.timeline_feature_editor(saved, result)()
        self.assertEqual(panel.effect.currentData(), 1)
        panel.effect.setCurrentIndex(panel.effect.findData(-1))
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertEqual(panel.fields['depth'].stored_expression(), '-(relief_depth)')
        panel.ok.click()
        carved = manager.parametric_graph
        self.assertFalse(inside(carved.latest_solid, 9.5, 0., 2.))
        self.assertTrue(manager.undo_solid())
        self.assertTrue(inside(manager.parametric_graph.latest_solid, 10.5, 0., 2.))
        self.assertTrue(manager.redo_solid())
        self.assertFalse(inside(manager.parametric_graph.latest_solid, 9.5, 0., 2.))
        self.assertIsNone(manager.operation_scene_click)
        owner.report_status.assert_not_called()


if __name__ == '__main__':
    unittest.main()
