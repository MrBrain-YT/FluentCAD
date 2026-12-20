"""Native arc-length pose transport for the associative body Pattern on Path."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest

import build123d as cad
import numpy as np

from test_planar_patch_surface import _brep
import test_rendered_measure as measure_fixture
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.path_pattern import (PATH_DIRECTION_PATTERN_KIND, PATH_PATTERN_KIND, build_path_pattern,
                                   eligible_sketch_paths, open_path)
from UI.model.snapshot import load_snapshot, save_snapshot


def scene_graph():
    seed = Feature.create('Asymmetric seed', 'frozen_body',
                          {'brep': encode_body(cad.Box(5., 2., 3.).translate((10., 0., 0.)))})
    plane = Feature.create('XY', 'datum_plane', {})
    arc = Feature.create('Circular quarter-arc', 'planar_sketch', {
        'points': {'a': ['r', 0.], 'b': [0., 'r'], 'm': ['r * .7071067811865476', 'r * .7071067811865476']},
        'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
    }, plane.id)
    corner = Feature.create('Corner', 'planar_sketch', {
        'points': {'a': [10., 0.], 'b': [16., 0.], 'c': [16., 12.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
    }, plane.id)
    graph = FeatureGraph([seed, plane, arc, corner], {'r': '10', 'n': '3', 'd': '7'})
    return graph, seed, arc, corner


def feature(graph, seed, arc):
    refs = next(refs for _, refs, _ in eligible_sketch_paths(graph.features, graph.results) if refs[0][0] == arc.id)
    return Feature.create('Follow arc tangent', PATH_DIRECTION_PATTERN_KIND, {
        'path': refs, 'body_targets': [solid_body_reference(graph.latest_solid.solids(), graph.body_names[seed.id], 0)],
        'count': 'n', 'reverse': False, 'path_distribution': 'full_path', 'distance': 'd',
    }, seed.id)


class PathDirectionModelTest(unittest.TestCase):
    def test_exact_positions_and_face_orientations_along_tilted_major_arc_both_traversals(self):
        plane = cad.Plane((3., -2., 5.), (1., 1., 0.), (1., -1., 2.))
        edge = cad.Edge.make_circle(10., plane, start_angle=10., end_angle=250.)
        for reverse in (False, True):
            traced = cad.Wire([edge.reversed() if reverse else edge])
            start = traced.position_at(0)
            seed = cad.Box(4., 2., 3.).moved(cad.Pos(*tuple(start + cad.Vector(2., -1., 1.))))
            other = cad.Box(3., 1., 6.).moved(cad.Pos(*tuple(start + cad.Vector(3., 1., 4.))))
            shape = cad.Part([seed, other])
            before = _brep(shape)
            target = build_path_pattern(shape, (0, 1), traced, 5, 'full_path', 0., follow=True)
            self.assertEqual(len(target.solids()), 10)
            self.assertTrue(all(a.is_same(b) for a, b in zip(shape.solids(), target.solids())))
            for slot in range(1, 5):
                angle = math.radians((-1. if reverse else 1.) * slot * 60.)
                current = traced.position_at(slot / 4.)
                axis = np.asarray(tuple(plane.z_dir))
                def rotate(vector):
                    return (vector * math.cos(angle) + np.cross(axis, vector) * math.sin(angle)
                            + axis * np.dot(axis, vector) * (1. - math.cos(angle)))
                for index, reference in enumerate(shape.solids()):
                    copy = target.solids()[2 * slot + index]
                    np.testing.assert_allclose(tuple(copy.center()), tuple(current + cad.Vector(
                        rotate(np.asarray(tuple(reference.center() - start))))), atol=1.e-8)
                    self.assertAlmostEqual(copy.volume, reference.volume, places=8)
                    for face in reference.faces():
                        expected_center = np.asarray(tuple(current)) + rotate(np.asarray(tuple(face.center() - start)))
                        actual = min(copy.faces(), key=lambda f: np.linalg.norm(np.asarray(tuple(f.center())) - expected_center))
                        np.testing.assert_allclose(tuple(actual.center()), expected_center, atol=1.e-8)
                        np.testing.assert_allclose(tuple(actual.normal_at()),
                                                   rotate(np.asarray(tuple(face.normal_at()))), atol=1.e-8)
            self.assertEqual(_brep(shape), before)
        line = cad.Wire([cad.Edge.make_line((0., 0., 0.), (0., 0., 12.))])
        same = build_path_pattern(seed, (0,), line, 3, 'spacing', 6., follow=True)
        translated = build_path_pattern(seed, (0,), line, 3, 'spacing', 6.)
        for a, b in zip(same.solids(), translated.solids()):
            np.testing.assert_allclose(tuple(a.center()), tuple(b.center()), atol=1.e-8)
            self.assertEqual(tuple(a.bounding_box().size), tuple(b.bounding_box().size))

    def test_editable_graph_lineage_archive_and_fail_closed_on_corner_or_spline(self):
        graph, seed, arc, corner = scene_graph()
        step = feature(graph, seed, arc)
        built = graph.inserting(4, [step])
        names = built.body_names[step.id]
        seed_name = graph.body_names[seed.id][0]
        self.assertEqual(names, (seed_name, f'{seed_name}/path-pattern:{step.id}:1',
                                 f'{seed_name}/path-pattern:{step.id}:2'))
        self.assertEqual(feature_dependencies(step), {seed.id, arc.id})
        self.assertIs(built.results[seed.id], graph.results[seed.id])
        np.testing.assert_allclose(tuple(built.latest_solid.solids()[-1].center()), (0., 10., 0.), atol=1.e-8)
        np.testing.assert_allclose(tuple(built.latest_solid.solids()[-1].bounding_box().size), (2., 5., 3.), atol=1.e-8)
        legacy = built.replacing(replace(step, kind=PATH_PATTERN_KIND))
        self.assertEqual(legacy.body_names[step.id], names)
        np.testing.assert_allclose(tuple(legacy.latest_solid.solids()[-1].bounding_box().size), (5., 2., 3.), atol=1.e-8)
        corner_refs = next(refs for _, refs, _ in eligible_sketch_paths(graph.features, graph.results)
                           if refs[0][0] == corner.id)
        with self.assertRaisesRegex(ValueError, 'one straight segment or one open circular arc'):
            built.replacing(replace(step, parameters={**step.parameters, 'path': corner_refs}))
        spline = cad.Wire([cad.Edge.make_spline([(0, 0, 0), (1, 1, 0), (2, 0, 0)])])
        with self.assertRaisesRegex(ValueError, 'one straight segment or one open circular arc'):
            build_path_pattern(graph.latest_solid, (0,), spline, 3, 'full_path', 0., follow=True)
        self.assertIn(step.id, built.with_suppression([arc.id], True).blocked)
        built.set_parameters({'r': '12', 'n': '4', 'd': '7'})
        np.testing.assert_allclose(tuple(built.latest_solid.solids()[-1].center()), (0., 10., 0.), atol=1.e-8)
        self.assertEqual(len(built.latest_solid.solids()), 4)
        # In spacing mode, measure the real arc-distance input, not chord length.
        spaced = built.replacing(replace(step, parameters={**step.parameters, 'count': 2, 'path_distribution': 'spacing'}))
        expected = (10. * math.cos(7. / 12.), 10. * math.sin(7. / 12.), 0.)
        np.testing.assert_allclose(tuple(spaced.latest_solid.solids()[-1].center()), expected, atol=1.e-8)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'follow.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [legacy.to_data()], 'redo': [spaced.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.features[-1].kind, PATH_DIRECTION_PATTERN_KIND)
        self.assertEqual(reopened.body_names[step.id], built.body_names[step.id])
        self.assertEqual(history, {'undo': [legacy.to_data()], 'redo': [spaced.to_data()]})
        np.testing.assert_allclose(tuple(reopened.latest_solid.solids()[-1].bounding_box().size), (2., 5., 3.), atol=1.e-8)


class PathDirectionViewportTest(unittest.TestCase):
    def setUp(self):
        measure_fixture.RenderedMeasureTest.setUpClass()
        fixture = self.fixture = measure_fixture.RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        self.layout = fixture.layout
        self.manager = fixture.manager
        self.plotter = fixture.native
        self.plotter.show(auto_close=False)

    def test_command_exact_preview_cancel_reverse_arrow_timeline_edit_and_history(self):
        graph, seed, arc, corner = scene_graph()
        self.manager.install_parametric_graph(graph, record=False)
        self.manager.project_selection.select([('body', 0)])
        self.assertTrue(self.layout.open_path_pattern())
        dialog = self.layout.active_operation_dialog
        dialog.path_picker.setCurrentIndex(2)
        dialog.path_orientation.setCurrentIndex(dialog.path_orientation.findData(PATH_DIRECTION_PATTERN_KIND))
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIn('planar_body_pattern_path', dialog.active_feature.parameters)
        # Three positions land away from the turn; four puts a copy at
        # 6 mm, on the exact sharp corner where no tangent frame exists.
        dialog.count_inputs['p'][0].setValue(4)
        dialog.flush_preview()
        self.assertIsNone(dialog.result_shape)
        self.assertIn('sharp path corner', dialog.message.text())
        self.assertNotIn('native_body_pattern_preview', self.plotter.actors)
        dialog.count_inputs['p'][0].setValue(3)
        dialog.path_picker.setCurrentIndex(1)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertFalse(self.plotter.actors['native_body_pattern_preview'].GetPickable())
        native = open_path(dialog.paths[0][1], graph.results)
        self.assertIsNotNone(dialog.start_actor)
        first = dialog.start_actor.GetMapper().GetInput().GetCenter()
        self.assertLess((cad.Vector(first) - native.position_at(0)).length, 2.)
        dialog.reverse_path.setChecked(True)
        dialog.flush_preview()
        last = dialog.start_actor.GetMapper().GetInput().GetCenter()
        self.assertLess((cad.Vector(last) - native.position_at(1)).length, 2.)
        dialog.reject()
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn('native_body_pattern_preview', self.plotter.actors)
        self.assertTrue(self.plotter.actors['main_part'].GetVisibility())

        self.assertTrue(self.layout.open_path_pattern())
        dialog = self.layout.active_operation_dialog
        dialog.path_picker.setCurrentIndex(1)
        dialog.path_orientation.setCurrentIndex(dialog.path_orientation.findData(PATH_DIRECTION_PATTERN_KIND))
        dialog.flush_preview()
        preview_bounds = self.plotter.actors['native_body_pattern_preview'].GetMapper().GetInput().GetBounds()
        self.assertAlmostEqual(preview_bounds[3], 12.5)
        dialog.accept()
        step = self.manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, PATH_DIRECTION_PATTERN_KIND)
        self.assertEqual(len(self.manager.current_part.solids()), 3)

        self.assertTrue(self.layout.timeline_feature_editor(step, self.manager.parametric_graph)())
        edit = self.layout.active_operation_dialog
        self.assertEqual(edit.path_orientation.currentData(), PATH_DIRECTION_PATTERN_KIND)
        self.assertEqual(edit.path_picker.currentData(), step.parameters['path'])
        self.assertEqual(edit.body_picker.count(), 1)
        edit.path_orientation.setCurrentIndex(edit.path_orientation.findData(PATH_PATTERN_KIND))
        edit.accept()
        altered = self.manager.parametric_graph.features[-1]
        self.assertEqual(altered.id, step.id)
        self.assertEqual(altered.kind, PATH_PATTERN_KIND)
        np.testing.assert_allclose(tuple(self.manager.current_part.solids()[-1].bounding_box().size),
                                   (5., 2., 3.), atol=1.e-8)
        self.assertTrue(self.manager.undo_solid())
        np.testing.assert_allclose(tuple(self.manager.current_part.solids()[-1].bounding_box().size),
                                   (2., 5., 3.), atol=1.e-8)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.features[-1].kind, PATH_PATTERN_KIND)
        current = self.manager.parametric_graph
        history = self.manager.graph_undo.copy()
        self.assertTrue(self.layout.timeline_feature_editor(current.features[-1], current)())
        self.layout.active_operation_dialog.accept()
        self.assertIs(self.manager.parametric_graph, current)
        self.assertEqual(self.manager.graph_undo, history)
        self.assertNotIn('native_body_pattern_preview', self.plotter.actors)
