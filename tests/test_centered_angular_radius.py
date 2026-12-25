"""Centered angular readouts preserve their local radius when geometry moves."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.radial_dimension_history import dimension_history_change
from UI.model.sketch_dimensions import (
    ANGULAR_LABEL_RADIUS, ANGULAR_LABEL_RADIUS_ARCHIVE, ANGULAR_LABEL_RAYS, dimension_annotation, place_dimension,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(kind, *, legacy=False):
    support = Feature.create('Original sketch plane', 'datum_plane', {})
    if kind == 'arc_sweep':
        local = {'start': [4., 0.], 'end': [0., -4.], 'through': [-4., 0.]}
        refs = [['start', 'end', 'through']]
        entities = [{'type': 'arc', 'points': refs[0]}]
        value = 270.
    else:
        local = {'a': [0., 0.], 'b': [8., 0.], 'c': [0., 0.], 'd': [4., 4. * math.sqrt(3.)]}
        refs = [['c', 'd']] if kind == 'line_angle' else [['a', 'b'], ['c', 'd']]
        entities = [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}]
        value = 60.
    entry = {'kind': kind, 'entities': refs, 'value': value, 'driven': True}
    if legacy:
        entry['placement'] = [7., 2.]
    sketch = Feature.create('Offset angular dimension', 'planar_sketch', {
        'points': {name: [f'travel_x + ({x})', f'travel_y + ({y})'] for name, (x, y) in local.items()},
        'entities': entities, 'constraints': [entry],
    }, support.id)
    return FeatureGraph([support, sketch], {'travel_x': 0., 'travel_y': 0.}), sketch, entry


def annotation(graph, sketch, row=None):
    if row is None:
        row, = graph.feature_step(sketch.id).parameters['constraints']
    return dimension_annotation(row, graph.results[sketch.id].constraint_status, graph.values_for(sketch.id))


class CenteredAngularRadiusTest(TestCase):
    def test_dragged_default_angles_keep_relative_radius_bisector_and_value_after_translation(self):
        for kind in ('angle', 'line_angle', 'arc_sweep'):
            with self.subTest(kind=kind):
                graph, sketch, entry = design(kind)
                moved = graph.with_dimension_placement(sketch.id, 0, (6., 8.))
                saved, = moved.feature_step(sketch.id).parameters['constraints']
                self.assertTrue(saved['centered_angle_label'])
                self.assertAlmostEqual(saved[ANGULAR_LABEL_RADIUS], 10., places=9)
                self.assertEqual(saved['entities'], entry['entities'])
                self.assertEqual(saved['value'], entry['value'])
                baseline, paths, label = annotation(moved, sketch)
                np.testing.assert_allclose(baseline, paths[1][16], atol=1.e-9)
                self.assertAlmostEqual(np.linalg.norm(baseline), 10., places=8)
                self.assertIn(f'{entry["value"]:g}°', label)
                moved.set_parameters({'travel_x': 160., 'travel_y': -43.})
                after, shifted, text = annotation(moved, sketch)
                np.testing.assert_allclose(after, baseline + [160., -43.], atol=1.e-8)
                np.testing.assert_allclose(shifted[1], paths[1] + [160., -43.], atol=1.e-8)
                self.assertEqual(text, label)
                self.assertEqual(moved.feature_step(sketch.id).parameters['constraints'][0], saved)

    def test_pointer_selects_the_sector_without_setting_the_label_direction(self):
        graph, sketch, entry = design('angle')
        state = graph.results[sketch.id].constraint_status
        placed = place_dimension(entry, state, [2., 8.])
        self.assertAlmostEqual(abs(placed['value']), 120., places=8)
        row, paths, label = annotation(graph, sketch, placed)
        np.testing.assert_allclose(row, paths[1][16], atol=1.e-9)
        self.assertAlmostEqual(np.linalg.norm(row), math.hypot(2., 8.), places=9)
        self.assertGreater(np.linalg.norm(row - [2., 8.]), 1.)
        self.assertIn('120°', label)

    def test_pivot_click_does_not_replace_an_existing_radius_with_zero(self):
        graph, sketch, _ = design('angle')
        sized = graph.with_dimension_placement(sketch.id, 0, [0., 9.])
        at_pivot = sized.with_dimension_placement(sketch.id, 0, [0., 0.])
        self.assertEqual(at_pivot.feature_step(sketch.id).parameters['constraints'][0][ANGULAR_LABEL_RADIUS], 9.)
        np.testing.assert_allclose(annotation(at_pivot, sketch)[0], annotation(sized, sketch)[0])

    def test_older_manual_angles_still_keep_their_saved_absolute_label(self):
        graph, sketch, _ = design('angle', legacy=True)
        changed = graph.with_dimension_placement(sketch.id, 0, [8., 1.])
        self.assertNotIn(ANGULAR_LABEL_RADIUS, changed.feature_step(sketch.id).parameters['constraints'][0])
        graph.set_parameters({'travel_x': 1., 'travel_y': -2.})
        np.testing.assert_allclose(annotation(graph, sketch)[0], [7., 2.], atol=1.e-9)

    def test_upgrade_of_manual_centered_angle_preserves_the_original_opposite_rays(self):
        graph, sketch, entry = design('angle')
        legacy = {**entry, 'centered_angle_label': True, 'placement': [-6., -3.]}
        graph = graph.replacing(replace(sketch, parameters={**sketch.parameters, 'constraints': [legacy]}))
        prior, _, _ = annotation(graph, sketch)
        self.assertTrue(np.all(prior < 0.))
        moved = graph.with_dimension_placement(sketch.id, 0, [-8., -3.])
        row, = moved.feature_step(sketch.id).parameters['constraints']
        self.assertEqual(row[ANGULAR_LABEL_RAYS], [-1, -1])
        self.assertEqual(row['entities'], legacy['entities'])
        relative, _, _ = annotation(moved, sketch)
        self.assertTrue(np.all(relative < 0.))
        moved.set_parameters({'travel_x': -80., 'travel_y': 70.})
        np.testing.assert_allclose(annotation(moved, sketch)[0], relative + [-80., 70.], atol=1.e-8)

    def test_radius_undo_and_redo_reuse_exact_solved_sketch(self):
        graph, sketch, _ = design('angle')
        placed = graph.with_dimension_placement(sketch.id, 0, [0., 9.])
        for before, after in ((graph, placed), (placed, graph)):
            transition = dimension_history_change(before.to_data(), after.to_data(), sketch.id)
            self.assertIsNotNone(transition)
            restored = transition.reuse_solved_graph(before, sketch.id, after.to_data())
            self.assertIs(restored.results[sketch.id], before.results[sketch.id])
            self.assertEqual(restored.to_data(), after.to_data())

    def test_archive_version_is_required_even_when_only_redo_has_a_radius(self):
        old, sketch, _ = design('angle')
        newer = old.with_dimension_placement(sketch.id, 0, [0., 9.])
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Angular label edit.fcad')
            save_snapshot(filename, None, [], [], feature_graph=old,
                          graph_history={'undo': [], 'redo': [newer.to_data()]})
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], ANGULAR_LABEL_RADIUS_ARCHIVE)
            _, _, _, loaded, history = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(loaded.to_data(), old.to_data())
            self.assertEqual(history['redo'], [newer.to_data()])
            meta['version'] = 1
            files['manifest.json'] = json.dumps(meta)
            with ZipFile(filename, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'angular label radius archive version'):
                load_snapshot(filename)

    def test_invalid_radii_never_enter_a_feature_graph(self):
        graph, sketch, entry = design('angle')
        for radius in (True, 0., -1., '5 mm', float('nan'), 1.e8):
            with self.subTest(radius=radius), self.assertRaisesRegex(ValueError, 'finite positive arc radius'):
                graph.replacing(replace(sketch, parameters={**sketch.parameters, 'constraints': [{
                    **entry, 'centered_angle_label': True, ANGULAR_LABEL_RADIUS: radius,
                }]}))

    def test_explicit_and_legacy_sectors_move_to_the_exact_opposite_arc(self):
        for style in ('default', 'legacy', 'explicit', 'supplement'):
            with self.subTest(style=style):
                graph, sketch, row = design('angle', legacy=style == 'legacy')
                if style in ('explicit', 'supplement'):
                    state = graph.results[sketch.id].constraint_status
                    row = place_dimension(row, state, [7., 2.] if style == 'explicit' else [2., 8.])
                    graph = graph.replacing(replace(sketch, parameters={**sketch.parameters, 'constraints': [row]}))
                _, old_paths, label = annotation(graph, sketch)
                moved = graph.with_opposite_angular_label(sketch.id, 0)
                anchor, new_paths, new_label = annotation(moved, sketch)
                np.testing.assert_allclose(new_paths[1], -old_paths[1], atol=1.e-9)
                np.testing.assert_allclose(anchor, new_paths[1][16], atol=1.e-9)
                self.assertEqual(new_label, label)
                self.assertIs(moved.results[sketch.id], graph.results[sketch.id])
                saved, = moved.feature_step(sketch.id).parameters['constraints']
                for field in ('kind', 'entities', 'value', 'driven', 'angle_sector'):
                    self.assertEqual(saved.get(field), row.get(field))
                second = moved.with_opposite_angular_label(sketch.id, 0)
                np.testing.assert_allclose(annotation(second, sketch)[1][1], old_paths[1], atol=1.e-9)

    def test_opposite_presentation_keeps_bound_driving_angle_editable_and_survives_reload(self):
        graph, sketch, row = design('angle')
        row = {**row, 'value': 'turn + 5', 'driven': False, 'angle_sector': True}
        graph.set_parameters({'travel_x': 0., 'travel_y': 0., 'turn': 55.})
        graph = graph.replacing(replace(sketch, parameters={**sketch.parameters, 'constraints': [row]}))
        opposite = graph.with_opposite_angular_label(sketch.id, 0)
        data = opposite.to_data()
        self.assertIn('60°', annotation(opposite, sketch)[2])
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Opposite.fcad')
            save_snapshot(filename, None, [], [], feature_graph=opposite)
            _, _, _, loaded = load_snapshot(filename, include_feature_graph=True)
        self.assertEqual(loaded.to_data(), data)
        np.testing.assert_allclose(annotation(loaded, sketch)[0], annotation(opposite, sketch)[0])
        loaded.set_parameters({'travel_x': 6., 'travel_y': 2., 'turn': 70.})
        self.assertIn('75°', annotation(loaded, sketch)[2])
        self.assertEqual(loaded.feature_step(sketch.id).parameters['constraints'][0]['value'], 'turn + 5')

    def test_one_reversed_explicit_ray_cannot_masquerade_as_a_display_edit(self):
        graph, sketch, row = design('angle')
        spoofed = {**row, 'angle_sector': True, 'centered_angle_label': True,
                   ANGULAR_LABEL_RADIUS: 5., ANGULAR_LABEL_RAYS: [-1, 1]}
        with self.assertRaisesRegex(ValueError, 'Invalid fixed rays'):
            graph.replacing(replace(sketch, parameters={**sketch.parameters, 'constraints': [spoofed]}))
        line, other, _ = design('line_angle')
        with self.assertRaisesRegex(ValueError, 'between two lines'):
            line.with_opposite_angular_label(other.id, 0)

    def test_named_reference_keeps_its_published_value_and_original_rays(self):
        graph, sketch, row = design('angle')
        row['parameter_name'] = 'bend'
        graph = graph.replacing(replace(sketch, parameters={**sketch.parameters, 'constraints': [row]}))
        candidate = graph.with_opposite_angular_label(sketch.id, 0)
        self.assertAlmostEqual(candidate.values_for()['bend'], 60.)
        self.assertEqual(candidate.feature_step(sketch.id).parameters['constraints'][0]['parameter_name'], 'bend')
        self.assertEqual(annotation(graph, sketch)[2], annotation(candidate, sketch)[2])
