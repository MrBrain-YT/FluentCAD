"""A full rectangular sheet bends around a persistent interior sketch line."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import ezdxf

from UI.model.feature_graph import Feature
from UI.model.sheet_line_bend import LINE_BEND_KIND
from UI.model.sheet_flat_pattern import (SHEET_FLAT_PATTERN_KIND, export_flat_pattern_dxf,
                                         flat_pattern_input, flat_pattern_parameters)
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


def with_bend_line(*, x=20., rotated=False):
    graph, base = flat(rotated=rotated)
    plane = graph.feature_step(base.input_id).input_id
    ref = Feature.create('Bend line', 'planar_sketch', {
        'points': {'s': [x, 0.], 'e': [x, 20.]},
        'entities': [{'type': 'line', 'points': ['s', 'e'], 'construction': True}],
    }, plane)
    return graph.inserting(len(graph.features), [ref]), base, ref


class SheetLineBendTest(unittest.TestCase):
    def test_graph_bend_preserves_volume_identity_and_reload(self):
        graph, base, ref = with_bend_line(rotated=True)
        (curve, _), = graph.results[ref.id].projectable_curves
        for direction in ('positive', 'negative'):
            bend = Feature.create('Fold', LINE_BEND_KIND, {
                'line_sketch': ref.id, 'line_edge': curve, 'toward': 'max', 'direction': direction,
                'radius': 'inside', 'angle': 'bend',
            }, base.id)
            bent = graph.inserting(len(graph.features), [bend])
            self.assertIn(bend.id, bent.results)
            self.assertEqual(bent.body_names[bend.id], graph.body_names[base.id])
            self.assertAlmostEqual(bent.latest_solid.volume, graph.latest_solid.volume, places=6)
            radii = [face.radius for face in bent.latest_solid.faces() if face.geom_type == cad.GeomType.CYLINDER]
            self.assertEqual(sorted(round(r, 8) for r in radii), [3., 5.])
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'bend.fcad'
            save_snapshot(target, bent.latest_solid, [], [], feature_graph=bent)
            self.assertEqual(archive_version(target), 168)
            reloaded = load_snapshot(target, include_feature_graph=True)[-1]
        self.assertIn(bend.id, reloaded.results)

    def test_developed_center_tracks_saved_sketch_and_dxf_matches_blank(self):
        graph, base, ref = with_bend_line(x=17.)
        (curve, _), = graph.results[ref.id].projectable_curves
        bend = Feature.create('Fold', LINE_BEND_KIND, {
            'line_sketch': ref.id, 'line_edge': curve, 'toward': 'min', 'direction': 'negative',
            'radius': 3., 'angle': 90.,
        }, base.id)
        bent = graph.inserting(len(graph.features), [bend])
        self.assertIn(bend.id, bent.results)
        spec = flat_pattern_input(bent, bend.id)
        original = spec.develop(.5)
        self.assertAlmostEqual(original.length, 40.)
        self.assertAlmostEqual(original.width, 20.)
        self.assertAlmostEqual(original.bend_center, 23.)  # Measured from the fixed X-max end.
        self.assertLess(spec.develop(.25).length, original.length)

        pattern = Feature.create('Saved blank', SHEET_FLAT_PATTERN_KIND,
                                 flat_pattern_parameters(.5, True, True), bend.id)
        saved = bent.inserting(len(bent.features), [pattern])
        edited = saved.replacing(replace(ref, parameters={**ref.parameters,
                                         'points': {'s': [21., 0.], 'e': [21., 20.]}}))
        blank = edited.results[pattern.id]
        self.assertAlmostEqual(blank.length, 40.)
        self.assertAlmostEqual(blank.bend_center, 19.)
        with TemporaryDirectory() as folder:
            target = export_flat_pattern_dxf(blank, Path(folder) / 'developed', extents=True)
            data = ezdxf.readfile(target)
            (middle,) = [edge for edge in data.modelspace().query('LINE') if edge.dxf.layer == 'BEND_CENTER_DOWN']
            self.assertAlmostEqual(middle.dxf.start.x, blank.bend_center)
            self.assertAlmostEqual(middle.dxf.end.y, blank.width)

    def test_unfold_both_stationary_choices_preserve_cuts_when_refolding(self):
        import math

        graph, base, ref = with_bend_line(rotated=True)
        (curve, _), = graph.results[ref.id].projectable_curves
        bend = Feature.create('Fold', LINE_BEND_KIND, {
            'line_sketch': ref.id, 'line_edge': curve, 'toward': 'max', 'direction': 'positive',
            'radius': 3., 'angle': 90.,
        }, base.id)
        bent = graph.inserting(len(graph.features), [bend])
        for stationary in ('base', 'flange'):
            unfold = Feature.create('Develop', UNFOLD_KIND, {'k': .5, 'stationary': stationary}, bend.id)
            first = Feature.create('Fixed cut', UNFOLD_HOLE_KIND, {'x': 7., 'y': 10., 'diameter': 2.}, unfold.id)
            second = Feature.create('Moving cut', UNFOLD_HOLE_KIND, {'x': 32., 'y': 10., 'diameter': 2.}, first.id)
            refold = Feature.create('Return', REFOLD_KIND, {}, second.id)
            model = bent.inserting(len(bent.features), [unfold, first, second, refold])
            self.assertAlmostEqual(model.results[unfold.id].volume, bent.latest_solid.volume, places=6)
            self.assertEqual(model.latest_solid_id, refold.id)
            self.assertAlmostEqual(model.latest_solid.volume, bent.latest_solid.volume - 4. * math.pi, places=6)
            blank = flat_pattern_input(model, refold.id).develop(.5)
            self.assertEqual(len(blank.holes), 2)
            for hole, expected in zip(blank.holes, ((7., 10., 1.), (32., 10., 1.)), strict=True):
                for actual, wanted in zip(hole, expected, strict=True):
                    self.assertAlmostEqual(actual, wanted)
            self.assertEqual(model.body_names[refold.id], bent.body_names[bend.id])

    def test_short_reference_fails_without_replacing_flat_body(self):
        graph, base, ref = with_bend_line()
        (curve, _), = graph.results[ref.id].projectable_curves
        bend = Feature.create('Fold', LINE_BEND_KIND, {
            'line_sketch': ref.id, 'line_edge': curve, 'toward': 'min', 'direction': 'positive',
            'radius': 3., 'angle': 90.,
        }, base.id)
        bent = graph.inserting(len(graph.features), [bend])
        edited = bent.replacing(replace(ref, parameters={**ref.parameters, 'points': {'s': [20., 2.], 'e': [20., 19.]}}))
        self.assertIn('opposite sheet edges', edited.blocked[bend.id])
        self.assertEqual(edited.latest_solid_id, base.id)
