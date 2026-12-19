"""Single-bend sheet unfolding and folding-back acceptance."""
import math
from pathlib import Path
import tempfile
import unittest

import ezdxf

from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, export_flat_pattern_dxf, flat_pattern_input
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


def append(graph, kind, parameters):
    step = Feature.create(kind, kind, parameters, graph.latest_solid_id)
    return graph.inserting(len(graph.features), [step]), step


class SheetUnfoldTest(unittest.TestCase):
    def test_preserve_lineage_and_exact_refold_with_both_stationary_legs(self):
        for stationary in ('base', 'flange'):
            with self.subTest(stationary=stationary), tempfile.TemporaryDirectory() as directory:
                original, base = flat('reverse', rotated=True, stock_location=(-60., -60., -60.))
                edge = Feature.create('Flange', EDGE_FLANGE_KIND, edge_flange_parameters(
                    'x-min', 'negative', 'inside', 'straight', 'bend'), base.id)
                folded = original.inserting(len(original.features), [edge])
                opened, unfold = append(folded, UNFOLD_KIND, {'k': .5, 'stationary': stationary})
                before, bent_sheet = folded.latest_solid.solids()
                self.assertEqual(opened.body_names[unfold.id], folded.body_names[edge.id])
                self.assertTrue(opened.latest_solid.solids()[0].is_same(before))
                self.assertAlmostEqual(opened.latest_solid.solids()[-1].volume, bent_sheet.volume, places=6)
                restored, _ = append(opened, REFOLD_KIND, {})
                self.assertTrue(restored.latest_solid.solids()[-1].is_same(bent_sheet))
                with self.assertRaisesRegex(ValueError, 'clear of the bend'):
                    append(opened, UNFOLD_HOLE_KIND, {'x': 40., 'y': 10., 'diameter': 2.})
                cut, _ = append(opened, UNFOLD_HOLE_KIND, {'x': 10., 'y': 5., 'diameter': 2.})
                cut, _ = append(cut, UNFOLD_HOLE_KIND,
                                {'x': 4. * math.pi / 2. + 44., 'y': 9., 'width_x': 2., 'width_y': 1.5, 'angle': 25.})
                closed, refold = append(cut, REFOLD_KIND, {})
                self.assertTrue(closed.latest_solid.solids()[0].is_same(before))
                self.assertEqual(closed.body_names[refold.id], folded.body_names[edge.id])
                self.assertAlmostEqual(closed.latest_solid.solids()[-1].volume,
                                       bent_sheet.volume - 2. * (math.pi + 3.), places=5)
                spec = flat_pattern_input(closed, refold.id)
                original_k, changed_k = spec.develop(.5), spec.develop(.7)
                self.assertEqual(changed_k.holes, ((10., 5., 1.),))
                self.assertAlmostEqual(original_k.rectangles[0][0] - original_k.bend_end, 4.)
                self.assertAlmostEqual(changed_k.rectangles[0][0] - changed_k.bend_end, 4.)
                self.assertAlmostEqual(2. * original_k.area, closed.latest_solid.solids()[-1].volume)
                saved = Feature.create('Cut blank', SHEET_FLAT_PATTERN_KIND,
                                       {'k': .7, 'centerline': True, 'extents': True}, refold.id)
                closed = closed.inserting(len(closed.features), [saved])
                self.assertEqual(closed.results[saved.id], changed_k)
                destination = Path(directory) / 'punches.dxf'
                export_flat_pattern_dxf(changed_k, destination)
                drawing = ezdxf.readfile(destination).modelspace()
                circle, = drawing.query('CIRCLE[layer=="CUT_INNER"]')
                self.assertEqual(tuple(circle.dxf.center), (10., 5., 0.))
                inner, = drawing.query('LWPOLYLINE[layer=="CUT_INNER"]')
                self.assertTrue(inner.closed)
                path = Path(directory) / 'unfold.fcad'
                save_snapshot(path, closed.latest_solid, [], [], feature_graph=closed)
                self.assertEqual(archive_version(path), 145)
                loaded = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(loaded.to_data(), closed.to_data())


    def test_rotated_obround_refolds_and_exports_exact_semicircular_ends(self):
        original, base = flat('reverse', rotated=True, stock_location=(-60., -60., -60.))
        edge = Feature.create('Edge Flange', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-min', 'negative', 'inside', 'straight', 'bend'), base.id)
        folded = original.inserting(len(original.features), [edge])
        opened, _ = append(folded, UNFOLD_KIND, {'k': .5, 'stationary': 'flange'})
        shot = {'x': 40. + 2. * math.pi + 4., 'y': 9., 'slot_length': 5., 'slot_width': 2., 'angle': 32.}
        cut, _ = append(opened, UNFOLD_HOLE_KIND, shot)
        closed, refold = append(cut, REFOLD_KIND, {})
        removed = 2. * (6. + math.pi)
        self.assertAlmostEqual(opened.latest_solid.solids()[-1].volume - cut.latest_solid.solids()[-1].volume,
                               removed, places=5)
        self.assertAlmostEqual(folded.latest_solid.solids()[-1].volume - closed.latest_solid.solids()[-1].volume,
                               removed, places=5)
        self.assertEqual(folded.body_names[edge.id], closed.body_names[refold.id])
        self.assertTrue(closed.latest_solid.solids()[0].is_same(folded.latest_solid.solids()[0]))
        spec = flat_pattern_input(closed, refold.id)
        pattern = spec.develop(.7)
        self.assertAlmostEqual(pattern.slots[0][0] - pattern.bend_end, 4.)
        self.assertEqual(pattern.slots[0][1:], (9., 5., 2., 32.))
        self.assertAlmostEqual(2. * spec.develop(.5).area, closed.latest_solid.solids()[-1].volume, places=5)
        with self.assertRaisesRegex(ValueError, 'clear of the bend'):
            append(opened, UNFOLD_HOLE_KIND, dict(shot, x=40.))
        with self.assertRaisesRegex(ValueError, 'length must be greater'):
            append(opened, UNFOLD_HOLE_KIND, dict(shot, slot_length=2.))
        with self.assertRaisesRegex(ValueError, 'overlaps an earlier'):
            append(cut, UNFOLD_HOLE_KIND, shot)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'slot.dxf'
            export_flat_pattern_dxf(pattern, target)
            loop, = ezdxf.readfile(target).modelspace().query('LWPOLYLINE[layer=="CUT_INNER"]')
            self.assertTrue(loop.closed)
            self.assertEqual([point[2] for point in loop.get_points('xyb')], [0., 1., 0., 1.])
            snapshot = Path(directory) / 'slot.fcad'
            save_snapshot(snapshot, closed.latest_solid, [], [], feature_graph=closed)
            self.assertEqual(archive_version(snapshot), 158)
            self.assertEqual(load_snapshot(snapshot, include_feature_graph=True)[-1].to_data(), closed.to_data())
