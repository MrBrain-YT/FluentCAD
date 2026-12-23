"""Exact compatible polygon bores with stable, explicit correspondence."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.loft_rims import section_rims
from UI.model.polygon_direction_loft import POLYGON_DIRECTION, POLYGON_DIRECTION_ARCHIVE
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def section(height, positions, *, half=.7):
    xy = cad.Plane((0., 0., height))
    outer = cad.Wire.make_rect(16., 16., xy)
    holes = [cad.Wire.make_rect(2.*half, 2.*half, cad.Plane((x,y,height))) for x, y in positions]
    return cad.Face(outer, holes)


def index_of(profile, center):
    choices = [i for i, hole in enumerate(profile.inner_wires(), 1)
               if (cad.Face(hole).center(cad.CenterOf.MASS)-cad.Vector(*center)).length <= 1.e-6]
    index, = choices
    return index


def two_bore_graph():
    features, selections = [], []
    centers = (((-4., 0.), (4., 0.)), ((0., -4.), (0., 4.)), ((2., -4.), (-2., 4.)))
    heights = (0., 10., 21.)
    for z, holes in zip(heights, centers, strict=True):
        plane = Feature.create('Bore station', 'datum_plane', {'origin': [0., 0., z]})
        loops = [(0., 0., 8.), *((x, y, .7) for x, y in holes)]
        points, lines = {}, []
        for i, (x, y, half) in enumerate(loops):
            names = [f'r{i}{j}' for j in range(4)]
            for name, (dx, dy) in zip(names, ((-1,-1),(1,-1),(1,1),(-1,1)), strict=True):
                points[name] = [x+dx*half, y+dy*half]
            lines.append({'type': 'line', 'points': [*names, names[0]]})
        sketch = Feature.create('Two named holes', 'planar_sketch', {'points': points, 'entities': lines}, plane.id)
        features.extend((plane, sketch))
        selections.append({'sketch_id': sketch.id, 'profile_index': 0})
    graph = FeatureGraph(features, {'rise': '89 deg'})
    keys = []
    for row, z, pair in zip(selections, heights, centers, strict=True):
        sketch = graph.results[row['sketch_id']]
        profile_index = next(i for i, face in enumerate(sketch.profiles) if len(face.inner_wires()) == 2)
        row['profile_index'] = profile_index
        face = sketch.profiles[profile_index]
        rims = section_rims(sketch, face)
        keys.append(tuple(rims[index_of(face, (*position, z))][0] for position in pair))
    matches = [[i, left, right] for i, (start, stop) in enumerate(zip(keys, keys[1:]))
               for left, right in zip(start, stop, strict=True)]
    step = Feature.create('Matched polygon bores', 'loft', {
        'sections': selections, POLYGON_DIRECTION: True, 'hole_matches': matches,
        'loft_takeoff': {'start': {'angle': 'rise', 'weight': 1.1}},
    })
    return graph, selections, keys, step


class MultiplePolygonBoreModelTest(unittest.TestCase):
    def test_separating_axis_can_change_mid_interval_without_losing_either_bore(self):
        start = section(0., ((-4., 0.), (4., 0.)))
        end = section(10., ((0., -4.), (0., 4.)))
        a, b = index_of(start, (-4.,0.,0.)), index_of(start, (4.,0.,0.))
        c, d = index_of(end, (0.,-4.,10.)), index_of(end, (0.,4.,10.))
        opts = {'polygon_direction': True, 'takeoff': {'start': (90., 1.)}}
        with self.assertRaisesRegex(ValueError, 'Match every polygon bore'):
            build_sketch_loft([start,end], **opts)
        with self.assertRaisesRegex(ValueError, 'one-to-one'):
            build_sketch_loft([start,end], hole_matches={0:{a:c}}, **opts)
        result = build_sketch_loft([start,end], hole_matches={0:{a:c,b:d}}, **opts)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_inside((-2., -2., 5.)))
        self.assertFalse(result.is_inside((2., 2., 5.)))
        self.assertTrue(result.is_inside((0., 0., 5.)))
        self.assertAlmostEqual(result.volume, start.area*10., places=6)
        self.assertEqual(sum(len(face.inner_wires()) == 2 for face in result.faces()), 2)

    def test_crossing_or_touching_stable_tracks_refuse_valid_end_sections(self):
        start = section(0., ((-4., 0.), (4., 0.)), half=1.)
        end = section(12., ((4., 0.), (-4., 0.)), half=1.)
        a = index_of(start, (-4., 0., 0.))
        b = index_of(start, (4., 0., 0.))
        c = index_of(end, (4., 0., 12.))
        d = index_of(end, (-4., 0., 12.))
        with self.assertRaisesRegex(ValueError, 'touch or overlap'):
            build_sketch_loft([start,end], polygon_direction=True, takeoff={'start': (90., 1.)},
                              hole_matches={0:{a:c,b:d}})
        safe = build_sketch_loft([start,end], polygon_direction=True, takeoff={'start': (90., 1.)},
                                 hole_matches={0:{a:d,b:c}})
        self.assertAlmostEqual(safe.volume, start.area*12., places=6)

    def test_saved_matches_survive_numeric_rebuild_and_invalid_permutation_is_atomic(self):
        graph, sections, keys, feature = two_bore_graph()
        built = graph.inserting(len(graph.features), [feature])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'polygon-bores.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), POLYGON_DIRECTION_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), built.to_data())
        loaded.set_parameters({'rise': '88 deg'})
        self.assertNotAlmostEqual(loaded.latest_solid.volume, built.latest_solid.volume)
        before = loaded.to_data()
        bad = [*feature.parameters['hole_matches'][:-1]]
        with self.assertRaisesRegex(ValueError, 'Match every polygon bore'):
            loaded.replacing(replace(feature, parameters={**feature.parameters, 'hole_matches': bad}))
        self.assertEqual(loaded.to_data(), before)


class MultiplePolygonBoreViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_actual_match_tool_picks_each_contour_and_reopens_after_commit(self):
        graph, sections, keys, _ = two_bore_graph()
        manager = self.fixture(graph)
        selected = [(row['sketch_id'], row['profile_index']) for row in sections]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(selected, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.direction_widgets['start'][0].setChecked(True)
        dialog.polygon_direction.setChecked(True)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIn('Match every polygon bore', dialog.message.text())
        dialog.match_holes.setChecked(True)
        for level, (a,b) in enumerate(zip(keys, keys[1:])):
            dialog.match_interval.setCurrentIndex(level)
            for left, right in zip(a,b,strict=True):
                for side, key in enumerate((left, right)):
                    actor = next(actor for actor, item in dialog.hole_actors.items() if item == (side, key))
                    class Picker:
                        def GetActor(self):
                            return actor
                    with patch.object(manager, '_pick_actor', return_value=Picker()):
                        dialog.scene_click()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        candidate, feature = dialog.candidate, dialog.candidate.features[-1]
        dialog.accept()
        manager.install_parametric_graph(candidate)
        edit = LoftDialog(manager, feature_id=feature.id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertEqual(edit.candidate.features[-1].parameters['hole_matches'], feature.parameters['hole_matches'])
        self.assertTrue(edit.ok.isEnabled())
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
