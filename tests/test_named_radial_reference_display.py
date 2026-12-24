"""Show a published radius as a diameter without changing its parameter."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.sketch_dimensions import (
    RADIAL_REFERENCE_DISPLAY, RADIAL_REFERENCE_DISPLAY_ARCHIVE, dimension_annotation, update_sketch_dimension,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sketch_clipboard import capture_sketch_selection
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


def _model(*, arc=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    if arc:
        points = {'a': [-2., 0.], 'b': [2., 0.], 'm': [0., 2.]}
        entity = {'type': 'arc', 'points': ['a', 'b', 'm']}
        constraint = {'kind': 'arc_diameter', 'entities': [['a', 'b', 'm']], 'value': 4.,
                      'driven': True, 'parameter_name': 'arcSpan'}
    else:
        points = {'c': [0., 0.]}
        entity = {'type': 'circle', 'center': 'c', 'radius': 'base'}
        constraint = {'kind': 'radius', 'entities': [['c', '@circle:0']], 'value': 3.,
                      'driven': True, 'parameter_name': 'publishedRadius', 'placement': [5., 4.]}
    sketch = Feature.create('Named reference', 'planar_sketch',
                            {'points': points, 'entities': [entity], 'constraints': [constraint]}, plane.id)
    base = FeatureGraph([plane, sketch], {'base': 3.})
    if arc:
        return sketch, base
    key, = base.results[sketch.id].profile_keys
    extrusion = Feature.create('Height driven by the published radius', 'extrude',
                               {'distance': 'publishedRadius', 'profile_key': key}, sketch.id)
    return sketch, base.inserting(len(base.features), [extrusion])


class NamedRadialReferenceDisplayTest(unittest.TestCase):
    def test_radius_to_displayed_diameter_keeps_the_existing_published_parameter_and_shape(self):
        sketch, graph = _model()
        shape, results = graph.latest_solid, graph.results
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('presentation must not solve geometry')):
            changed = graph.with_radial_reference_display(sketch.id, 0)
            restored = changed.with_radial_reference_display(sketch.id, 0)
        self.assertIs(changed.latest_solid, shape)
        self.assertIs(changed.results[sketch.id], results[sketch.id])
        self.assertEqual(changed.measurements, graph.measurements)
        self.assertEqual(changed.measurements[sketch.id], {'publishedRadius': 3.})
        original, = graph.feature_step(sketch.id).parameters['constraints']
        displayed, = changed.feature_step(sketch.id).parameters['constraints']
        self.assertEqual(displayed, {**original, RADIAL_REFERENCE_DISPLAY: 'diameter'})
        self.assertEqual(restored.to_data(), graph.to_data())
        state = changed.results[sketch.id].constraint_status
        old_anchor, _, old_label = dimension_annotation(original, state, {})
        anchor, paths, label = dimension_annotation(displayed, state, {})
        np.testing.assert_array_equal(anchor, old_anchor)
        self.assertEqual(old_label, '(publishedRadius = R3)')
        self.assertEqual(label, '(⌀6 · publishedRadius = R3)')
        self.assertAlmostEqual(np.linalg.norm(paths[0][0]-paths[0][1]), 6.)
        self.assertAlmostEqual(shape.volume, math.pi*27., places=6)
        changed.set_parameters({'base': 4.})
        self.assertEqual(changed.measurements[sketch.id], {'publishedRadius': 4.})
        self.assertAlmostEqual(changed.latest_solid.volume, math.pi*64., places=6)
        self.assertEqual(dimension_annotation(displayed, changed.results[sketch.id].constraint_status, {})[2],
                         '(⌀8 · publishedRadius = R4)')

    def test_named_arc_diameter_can_display_the_radius_without_halving_its_variable(self):
        sketch, graph = _model(arc=True)
        changed = graph.with_radial_reference_display(sketch.id, 0)
        constraint, = changed.feature_step(sketch.id).parameters['constraints']
        self.assertEqual(constraint['kind'], 'arc_diameter')
        self.assertEqual(constraint[RADIAL_REFERENCE_DISPLAY], 'arc_radius')
        self.assertAlmostEqual(changed.measurements[sketch.id]['arcSpan'], 4.)
        _, _, label = dimension_annotation(constraint, changed.results[sketch.id].constraint_status, {},
                                           unit='cm', precision=(3, 3))
        self.assertEqual(label, '(R0.2 cm · arcSpan = ⌀0.4 cm)')
        renamed = update_sketch_dimension(changed, sketch.id, constraint, '', 0, driven=True, parameter_name='arcWidth')
        self.assertEqual(renamed.measurements[sketch.id], {'arcWidth': 4.})
        named, = renamed.feature_step(sketch.id).parameters['constraints']
        self.assertEqual(named[RADIAL_REFERENCE_DISPLAY], 'arc_radius')
        cleared = update_sketch_dimension(renamed, sketch.id, named, '', 0, driven=True, parameter_name='')
        entry, = cleared.feature_step(sketch.id).parameters['constraints']
        self.assertNotIn(RADIAL_REFERENCE_DISPLAY, entry)
        self.assertNotIn('parameter_name', entry)

    def test_copy_does_not_duplicate_a_published_variable_or_its_view_override(self):
        sketch, graph = _model()
        shown = graph.with_radial_reference_display(sketch.id, 0)
        data = capture_sketch_selection(shown, sketch.id, [('entity', 0)])
        copied, = data.constraints
        self.assertEqual(copied['kind'], 'radius')
        self.assertTrue(copied['driven'])
        self.assertNotIn('parameter_name', copied)
        self.assertNotIn(RADIAL_REFERENCE_DISPLAY, copied)
        self.assertEqual(shown.measurements[sketch.id], {'publishedRadius': 3.})

    def test_redo_only_contains_the_display_override_and_still_requires_its_archive_version(self):
        sketch, graph = _model()
        shown = graph.with_radial_reference_display(sketch.id, 0)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named display only in redo.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [shown.to_data()]})
            *_, opened, history = load_snapshot(snapshot, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual(history['redo'], [shown.to_data()])
            with ZipFile(snapshot) as zipped:
                self.assertEqual(json.loads(zipped.read('manifest.json'))['version'], RADIAL_REFERENCE_DISPLAY_ARCHIVE)

    def test_forged_mode_is_refused_and_the_exact_archive_requires_a_newer_header(self):
        sketch, graph = _model()
        shown = graph.with_radial_reference_display(sketch.id, 0)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Published radius shown as diameter.fcad')
            save_snapshot(snapshot, shown.latest_solid, [], [], feature_graph=shown)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), shown.to_data())
            self.assertEqual(reopened.measurements[sketch.id], graph.measurements[sketch.id])
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], RADIAL_REFERENCE_DISPLAY_ARCHIVE)
            saved['manifest.json'] = json.dumps({**manifest, 'version': RADIAL_REFERENCE_DISPLAY_ARCHIVE-1})
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'named radial reference display archive'):
                load_snapshot(snapshot, include_feature_graph=True)
        constraints = sketch.parameters['constraints']
        for field in ('arc_diameter', 'radius', 'horizontal_distance'):
            with self.subTest(presentation=field), self.assertRaisesRegex(RebuildError, 'named radial reference'):
                graph.edit(sketch.id, parameters={**sketch.parameters,
                           'constraints': [{**constraints[0], RADIAL_REFERENCE_DISPLAY: field}]})
        unnamed = {key: value for key, value in constraints[0].items() if key != 'parameter_name'}
        with self.assertRaisesRegex(RebuildError, 'named radial reference'):
            graph.edit(sketch.id, parameters={**sketch.parameters,
                       'constraints': [{**unnamed, RADIAL_REFERENCE_DISPLAY: 'diameter'}]})


class NamedRadialReferenceNativeContextTest(unittest.TestCase):
    def test_actual_russian_context_switch_updates_same_actors_undoes_and_refuses_a_stale_menu(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = _model()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        manager.set_history_selection([('constraint', 0)])
        menu = QtWidgets.QMenu(owner.window)
        self.addCleanup(menu.deleteLater)
        LayoutManager.add_sketch_context_items(owner, menu)
        action = next(item for item in menu.actions() if item.text() == 'Показывать диаметр')
        projection = manager.history_dimension_projection
        actors = projection.dimensions[0][0].actors
        line = manager.history_dimension_lines[0]
        old_faces = projection.dimensions[0][0].mesh.n_cells
        with patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame')), \
                patch.object(FeatureGraph, '_build', side_effect=AssertionError('do not rebuild for display')):
            action.trigger()
        self.assertIs(manager.history_dimension_projection, projection)
        self.assertIs(manager.history_dimension_lines[0], line)
        self.assertEqual(projection.dimensions[0][0].actors, actors)
        self.assertGreater(projection.dimensions[0][0].mesh.n_cells, old_faces)
        self.assertIn('⌀6 · publishedRadius = R3', manager.history_dimension_labels[0][1])
        decision = manager.history_edit_graph
        self.assertIs(decision.latest_solid, graph.latest_solid)
        action.trigger()
        self.assertIs(manager.history_edit_graph, decision)
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertTrue(manager.undo_solid())
        self.assertIn('publishedRadius = R3', manager.history_dimension_labels[0][1])
        self.assertNotIn('⌀', manager.history_dimension_labels[0][1])
        self.assertTrue(manager.redo_solid())
        self.assertIn('⌀6', manager.history_dimension_labels[0][1])
        manager.set_history_selection([('constraint', 0)])
        newer_menu = QtWidgets.QMenu(owner.window)
        self.addCleanup(newer_menu.deleteLater)
        LayoutManager.add_sketch_context_items(owner, newer_menu)
        next(item for item in newer_menu.actions() if item.text() == 'Показывать радиус').trigger()
        self.assertNotIn('⌀', manager.history_dimension_labels[0][1])
        self.assertEqual(manager.history_edit_graph.measurements[sketch.id], {'publishedRadius': 3.})
