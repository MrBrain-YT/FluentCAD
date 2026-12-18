"""Native 270-degree Rolled Hem, developed blank and replay."""
import math
from pathlib import Path
import tempfile
import unittest

import build123d as cad
import ezdxf

from UI.model.sheet_edge_flange import open_hem_parameters, rolled_hem_parameters
from UI.model.sheet_flat_pattern import export_flat_pattern_dxf, flat_pattern_input, flat_pattern_parameters
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat
from test_sheet_unfold import append


class RolledHemTest(unittest.TestCase):
    def test_rolled_edge_has_only_curl_and_keeps_stock_and_blank_volume(self):
        graph, _ = flat('reverse', rotated=True, stock_location=(-70., 5., 8.))
        stock, blank = graph.latest_solid.solids()
        rolled, hem = append(graph, 'sheet_edge_flange', rolled_hem_parameters('x-max', 'negative', 2.4))
        other, body = rolled.latest_solid.solids()
        self.assertTrue(stock.is_same(other))
        self.assertTrue(body.is_valid)
        self.assertEqual(sorted(round(f.radius, 8) for f in body.faces() if f.geom_type == cad.GeomType.CYLINDER),
                         [1.2, 3.2])
        allowance = 1.5 * math.pi * 2.2
        self.assertAlmostEqual(body.volume, blank.volume + 40. * allowance)
        spec = flat_pattern_input(rolled, hem.id)
        self.assertEqual(spec.angle, 270.)
        self.assertEqual(spec.straight, 0.)
        pattern = spec.develop(.5)
        self.assertEqual(pattern.straight_legs, (('base', 0., 40.),))
        self.assertAlmostEqual(pattern.length, 40. + allowance)
        self.assertEqual(pattern.bend_directions, ('negative',))
        unfolded, _ = append(rolled, UNFOLD_KIND, {'k': .5})
        self.assertAlmostEqual(unfolded.latest_solid.volume, rolled.latest_solid.volume)
        with self.assertRaises(ValueError):
            append(unfolded, UNFOLD_HOLE_KIND, {'x': 40. + allowance / 2., 'y': 6., 'diameter': 2.})
        punched, _ = append(unfolded, UNFOLD_HOLE_KIND, {'x': 12., 'y': 6., 'diameter': 2.})
        refolded, _ = append(punched, REFOLD_KIND, {})
        self.assertAlmostEqual(rolled.latest_solid.volume - refolded.latest_solid.volume, 2. * math.pi)
        history, developed = append(refolded, 'sheet_flat_pattern', flat_pattern_parameters(.5, True, True))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'roll.fcad'
            save_snapshot(target, history.latest_solid, [], [], feature_graph=history)
            self.assertEqual(archive_version(target), 148)
            *_, restored = load_snapshot(target, include_feature_graph=True)
            self.assertEqual(restored.results[developed.id], history.results[developed.id])
            path = export_flat_pattern_dxf(restored.results[developed.id], Path(tmp) / 'roll.dxf', extents=True)
            self.assertEqual(len(ezdxf.readfile(path).modelspace().query('CIRCLE')), 1)

    def test_open_hem_preserves_the_parallel_return_and_stationary_development(self):
        stock, _ = flat(rotated=True)
        hemmed, hem = append(stock, 'sheet_edge_flange', open_hem_parameters('x-min', 'positive', 3., 10.))
        spec = flat_pattern_input(hemmed, hem.id)
        self.assertEqual((spec.radius, spec.angle, spec.straight), (1.5, 180., 10.))
        blank = spec.develop(.5)
        self.assertAlmostEqual(hemmed.latest_solid.volume, (40. + math.pi * 2.5 + 10.) * 20. * 2.)
        opened, _ = append(hemmed, UNFOLD_KIND, {'k': .5, 'stationary': 'flange'})
        self.assertAlmostEqual(opened.latest_solid.volume, blank.area * 2.)
        restored, _ = append(opened, REFOLD_KIND, {})
        self.assertTrue(restored.latest_solid.is_same(hemmed.latest_solid))

    def test_refuses_roll_over_far_edge_and_unexpected_straight_return(self):
        graph, _ = flat()
        with self.assertRaisesRegex(ValueError, 'opposite edge'):
            append(graph, 'sheet_edge_flange', rolled_hem_parameters('y-min', 'positive', 40.))
        args = rolled_hem_parameters('x-max', 'positive', 2.)
        with self.assertRaisesRegex(ValueError, 'Invalid open hem'):
            append(graph, 'sheet_edge_flange', {**args, 'length': 4.})
