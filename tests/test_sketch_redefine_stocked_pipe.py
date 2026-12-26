"""Preserve independent stock when the recipient plane of a live Pipe changes."""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_sketch_redefine_fixed_section_pipe import (
    EXACT_CLOSED_CONIC_SKETCH_SECTION, conic_curves, design,
)
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS, STOCKED_FIXED_SECTION_PIPE_ARCHIVE
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def stocked_fixture(*, conic=True):
    if conic:
        graph, first, second, receiver, datum, pipe = design(
            lambda: conic_curves(lo=-5., hi=5.), EXACT_CLOSED_CONIC_SKETCH_SECTION,
            reverse=True, percent=72., thickness=.06)
    else:
        graph, first, second, receiver, datum, pipe = design(
            reverse=True, percent=60., thickness=.05)
    root = Feature.create('Stock A', 'primitive', {
        'type': 'box', 'dimensions': [3., 4., 5.], 'position': [40., -8., 4.],
    })
    base = Feature.create('Stock B', 'primitive', {
        'type': 'box', 'dimensions': [2., 3., 4.], 'position': [-30., 5., -4.],
    }, root.id)
    graph = graph.inserting(len(graph.features) - 1, [root, base])
    pipe = replace(pipe, parameters={**pipe.parameters, 'base_id': base.id})
    return graph.replacing(pipe), receiver, datum, root, base, pipe


class RedefineStockedPipeTest(TestCase):
    def assert_stocked_output(self, original, current, base, pipe):
        expected = (*original.body_names[base.id], 'body:' + pipe.id)
        self.assertEqual(len(expected), 3)
        self.assertEqual(original.body_names[pipe.id], expected)
        self.assertEqual(current.body_names[pipe.id], expected)
        self.assertEqual(current.body_names[base.id], expected[:-1])
        old_stock = tuple(original.results[base.id].solids())
        new_stock = tuple(current.results[base.id].solids())
        old = tuple(original.results[pipe.id].solids())
        new = tuple(current.results[pipe.id].solids())
        self.assertEqual(len(old), len(new))
        self.assertEqual(len(new), 3)
        for previous, latest, left, right in zip(old[:-1], new[:-1], old_stock, new_stock, strict=True):
            self.assertTrue(previous.is_same(left))
            self.assertTrue(latest.is_same(right))
            self.assertAlmostEqual(previous.volume, latest.volume, places=9)
            self.assertLess((previous.center() - latest.center()).length, 1.e-9)
        self.assertTrue(new[-1].is_valid)
        self.assertAlmostEqual(old[-1].volume, new[-1].volume, places=7)
        self.assertLess((old[-1].center() - new[-1].center()).length, 1.e-7)
        for corner in ('min', 'max'):
            self.assertLess((getattr(old[-1].bounding_box(), corner) -
                             getattr(new[-1].bounding_box(), corner)).length, 1.e-7)

    def test_linear_section_preserves_appended_body_and_stock_without_new_archive_marker(self):
        graph, receiver, datum, _, base, pipe = stocked_fixture(conic=False)
        baseline = graph.to_data()
        plan = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertFalse(plan.rigid_consumer_ids)
        self.assertEqual(plan.graph.feature_step(pipe.id), pipe)
        self.assertNotIn(FIXED_SECTION_PIPE_AXIS, pipe.parameters)
        self.assertNotEqual(plan.graph.feature_step(receiver.id).input_id,
                            graph.feature_step(receiver.id).input_id)
        self.assert_stocked_output(graph, plan.graph, base, pipe)
        self.assertEqual(graph.to_data(), baseline)

    def test_conic_section_reopens_and_keeps_driving_radius_with_stock_outside_sweep(self):
        graph, receiver, datum, root, base, pipe = stocked_fixture()
        prior_sketch = graph.results[receiver.id]
        path = dict(prior_sketch.linked_edges)[pipe.parameters['path'][0][1].removeprefix('derived:')]
        self.assertEqual(path.geom_type, cad.GeomType.ELLIPSE)
        self.assertTrue(path.is_closed)
        plan = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True)
        reviewed = plan.graph.feature_step(pipe.id)
        self.assertEqual(reviewed.parameters, {**pipe.parameters, FIXED_SECTION_PIPE_AXIS: list(prior_sketch.plane.z_dir)})
        self.assert_stocked_output(graph, plan.graph, base, pipe)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Stocked exact ellipse tube.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            with ZipFile(filename) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], STOCKED_FIXED_SECTION_PIPE_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            downgraded = Path(folder, 'Unsupported stocked axis.fcad')
            with ZipFile(downgraded, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaises(ValueError):
                load_snapshot(downgraded, include_feature_graph=True)
        self.assertEqual(loaded.feature_step(pipe.id), reviewed)
        self.assert_stocked_output(graph, loaded, base, pipe)
        before = tuple(loaded.results[pipe.id].solids())
        loaded.set_parameters({'radius_control': '4 mm'})
        live = tuple(loaded.results[pipe.id].solids())
        self.assertGreater(live[-1].volume, before[-1].volume * 1.3)
        self.assertEqual(loaded.body_names[pipe.id], ('body:' + root.id, 'body:' + base.id, 'body:' + pipe.id))
        for previous, latest in zip(before[:-1], live[:-1], strict=True):
            self.assertAlmostEqual(previous.volume, latest.volume, places=9)
            self.assertLess((previous.center() - latest.center()).length, 1.e-9)

    def test_transitively_sketch_authored_stock_is_not_a_stationary_pipe_base(self):
        graph, receiver, datum, _, _, pipe = stocked_fixture(conic=False)
        without_pipe = graph.to_data()
        without_pipe['features'] = [item for item in without_pipe['features'] if item['id'] != pipe.id]
        source = type(graph).from_data(without_pipe)
        pad = Feature.create('Moving pad', 'extrude', {
            'distance': 2., 'profile_key': source.results[receiver.id].profile_keys[0],
        }, receiver.id)
        stock = Feature.create('Additional body', 'primitive', {
            'type': 'box', 'dimensions': [2., 3., 4.], 'position': [-70., 5., -4.],
        }, pad.id)
        step = replace(pipe, parameters={**pipe.parameters, 'base_id': stock.id})
        linked = source.inserting(len(source.features), [pad, stock, step])
        frozen = linked.to_data()
        self.assertIn(step.id, linked.results)
        with self.assertRaises(ValueError):
            redefine_sketch_plane(linked, receiver.id, datum.id, allow_reorient=True)
        self.assertEqual(linked.to_data(), frozen)

    def test_native_preview_cancel_apply_and_undo_for_two_stock_bodies(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, receiver, datum, _, base, pipe = stocked_fixture(conic=False)
        manager, view = fixture.manager, fixture.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        original = graph.to_data()
        for accept in (False, True):
            errors = []

            def drive():
                dialog = view.panel_inputs.active_dialog
                try:
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(datum.id))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn('Трубы останутся на прежнем месте', dialog.review_label.text())
                    self.assertIn(pipe.name, dialog.review_label.text())
                    self.assert_stocked_output(graph, dialog.plan.graph, base, pipe)
                    self.assertEqual(manager.parametric_graph.to_data(), original)
                    dialog.confirm.click() if accept else dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            self.assertEqual(view.redefine_project_sketch_plane(receiver.id), accept)
            if errors:
                raise errors[0]
            self.assertEqual(len(manager.graph_undo), int(accept))
        self.assertEqual(manager.parametric_graph.feature_step(receiver.id).input_id, datum.id)
        self.assert_stocked_output(graph, manager.parametric_graph, base, pipe)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
