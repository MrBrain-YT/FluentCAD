"""Trimmed source surfaces can mirror across a separate native planar support."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

from PySide6 import QtCore, QtWidgets

from UI.main.surface_body_mirror_dialog import open_surface_body_mirror
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_body_mirror import INDEPENDENT_SURFACE_MIRROR_ARCHIVE, SURFACE_MIRROR_KIND
from UI.model.surface_construction_axis import planar_surface_selection
from test_trim_surface import model as trimmed_model
from test_sheet_base_flange import archive_version
import test_native_sketch_dimension_edit as native_fixture


def scene():
    graph, source, _, _ = trimmed_model()
    datum = Feature.create('Independent plane offset', 'datum_plane', {'origin': [30., -5., 'mirror_height']})
    sketch = Feature.create('Remote rectangular support', 'planar_sketch', {
        'points': {'a': [-1., -1.], 'b': [1., -1.], 'c': [1., 1.], 'd': [-1., 1.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, datum.id)
    graph.set_parameters({**graph.parameters, 'mirror_height': 6.})
    graph = graph.inserting(len(graph.features), [datum, sketch])
    patch = Feature.create('Named independent remote mirror patch', PATCH_KIND,
                           {'profile_key': graph.results[sketch.id].profile_keys[0]}, sketch.id)
    return graph.inserting(len(graph.features), [patch]), source, patch


def reference(graph, tool):
    return planar_surface_selection(SimpleNamespace(identity=tool.id, native=graph.results[tool.id]))


class IndependentPlaneSurfaceMirrorTest(unittest.TestCase):
    def test_trimmed_annulus_keeps_exact_opening_area_and_parent_motion_after_reopen(self):
        graph, source, support = scene()
        step = Feature.create('Mirror surface', SURFACE_MIRROR_KIND,
                              {'support': reference(graph, support), 'offset': 1.}, source.id)
        revised = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {source.id, support.id})
        self.assertIsNone(revised.latest_solid)
        original = graph.results[source.id].face
        result = revised.results[step.id].face
        self.assertAlmostEqual(result.center().Z, 11.)
        self.assertAlmostEqual(result.area, original.area)
        self.assertEqual(result.geom_type, original.geom_type)
        self.assertEqual(len(result.inner_wires()), len(original.inner_wires()))
        self.assertAlmostEqual(result.inner_wires()[0].edges()[0].radius, 1.)
        self.assertIs(revised.results[source.id], graph.results[source.id])
        with TemporaryDirectory() as root:
            path = Path(root, 'Annulus reflected across another surface.fcad')
            save_snapshot(path, None, [], [], feature_graph=revised)
            self.assertEqual(archive_version(path), INDEPENDENT_SURFACE_MIRROR_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), revised.to_data())
            legacy = graph.inserting(len(graph.features), [Feature.create(
                'Legacy surface mirror', SURFACE_MIRROR_KIND,
                {'support': {'kind': 'world', 'plane': 'XY'}, 'offset': 1.}, source.id)])
            original_path = Path(root, 'Legacy world plane mirror.fcad')
            save_snapshot(original_path, None, [], [], feature_graph=legacy)
            earlier = archive_version(original_path)
            with ZipFile(path) as saved:
                entries = {key: saved.read(key) for key in saved.namelist()}
            manifest = json.loads(entries['manifest.json'])
            with ZipFile(path, 'w') as saved:
                for key, value in entries.items():
                    saved.writestr(key, json.dumps({**manifest, 'version': earlier}) if key == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(path, include_feature_graph=True)
        reopened.set_parameters({**reopened.parameters, 'mirror_height': 8.5})
        self.assertAlmostEqual(reopened.results[step.id].face.center().Z, 16.)
        unavailable = reopened.with_suppression([support.id], True)
        self.assertIn(step.id, unavailable.blocked)
        self.assertNotIn(step.id, unavailable.results)

    def test_coincident_duplicate_and_self_reference_fail_without_changing_original(self):
        graph, source, support = scene()
        before = graph.to_data()
        same = Feature.create('Reflect onto the same plane', SURFACE_MIRROR_KIND,
                              {'support': reference(graph, support), 'offset': -3.}, source.id)
        graph_with_block = graph.inserting(len(graph.features), [same])
        self.assertIn('duplicate an area', graph_with_block.blocked[same.id])
        self.assertNotIn(same.id, graph_with_block.results)
        self_ref = Feature.create('Use myself as the plane', SURFACE_MIRROR_KIND,
                                  {'support': reference(graph, source), 'offset': 3.}, source.id)
        unavailable = graph.inserting(len(graph.features), [self_ref])
        self.assertIn('different independent surface', unavailable.blocked[self_ref.id])
        self.assertEqual(before, graph.to_data())

    def test_real_panel_previews_exact_copy_validates_live_support_before_commit_and_undoes(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view, plotter = fixture.manager, fixture.view, fixture.plotter
        graph, source, support = scene()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        original = graph.to_data()
        self.assertIsNone(manager.current_part)

        def run(hide=False):
            errors = []

            def started():
                dialog = view.panel_inputs.active_dialog
                try:
                    tool = dialog.findChild(QtWidgets.QComboBox, 'surfaceMirrorSupport')
                    field = dialog.findChild(QtWidgets.QDoubleSpinBox, 'surfaceMirrorOffset')
                    self.assertEqual(tool.findData(reference(graph, source)), -1)
                    tool.setCurrentIndex(tool.findData(reference(graph, support)))
                    self.assertIn(support.name, tool.currentText())
                    field.setValue(1.)
                    actor = plotter.actors['surface-body-mirror-preview']
                    self.assertFalse(actor.GetPickable())
                    self.assertFalse(actor.GetUseBounds())
                    self.assertIs(manager.parametric_graph, graph)
                    if hide:
                        view.set_surface_body_visibility(support.id, False)
                    dialog.accept()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, started)
            result = open_surface_body_mirror(view, surface_id=source.id)
            if errors:
                raise errors[0]
            self.assertNotIn('surface-body-mirror-preview', plotter.actors)
            return result

        self.assertFalse(run(hide=True))
        self.assertEqual(view.window.statusBar().currentMessage(), view.shell_language.text(
            'The selected support surface changed or is hidden. Select it again.'))
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(view.set_surface_body_visibility(support.id, True))
        self.assertTrue(run())
        self.assertEqual(len(manager.graph_undo), 1)
        applied = manager.parametric_graph
        mirror = applied.features[-1]
        self.assertAlmostEqual(applied.results[mirror.id].face.center().Z, 11.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
