"""Rebind to fixed origin planes or explicitly recenter within a plane."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtWidgets
import test_sketch_scene_constraints

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_origin_support import origin_support_parameters
from UI.model.sketch_redefine_plane import (
    compatible_redefine_origin_supports, compatible_redefine_planes, redefine_sketch_plane,
    redefine_sketch_plane_from_origin,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def layout(origin=(3., -2., 4.), *, before=(), after=()):
    datum = Feature.create('Original local frame', 'datum_plane', {'origin': list(origin)})
    sketch = Feature.create('Named rectangle', 'planar_sketch', {
        'points': {'s': [0, 0], 'e': ['length', 0], 'n': ['length', 2], 'w': [0, 2]},
        'entities': [{'type': 'line', 'points': list('senws')}],
        'constraints': [{'kind': 'fixed', 'entities': ['s'], 'value': [0, 0]}],
    }, datum.id)
    variables = {'length': 6., 'height': 3., 'coincident': 0.}
    partial = FeatureGraph([*before, datum, sketch], variables)
    profile = partial.results[sketch.id]
    extrude = Feature.create('Retained extrusion', 'extrude', {
        'distance': 'height', 'profile_key': profile.profile_keys[0], 'profile_index': 0,
        'profile_count': 1, 'profile_witness': sketch_profile_witness(profile, 0),
    }, sketch.id)
    return FeatureGraph([*before, datum, sketch, *after, extrude], variables), sketch, extrude


class RedefineOriginModelTest(unittest.TestCase):
    def test_xy_without_earlier_datum_inserts_one_fixed_support_and_survives_reopen(self):
        graph, sketch, solid = layout()
        original = graph.to_data()
        self.assertEqual(compatible_redefine_planes(graph, sketch.id), ())
        self.assertEqual([choice.name for choice in compatible_redefine_origin_supports(graph, sketch.id)], ['XY'])
        plan = redefine_sketch_plane_from_origin(graph, sketch.id, 'XY')
        candidate = plan.graph
        support = candidate.feature_step(candidate.feature_step(sketch.id).input_id)
        self.assertEqual(plan.origin_plane, 'XY')
        self.assertEqual(support.kind, 'datum_plane')
        self.assertEqual(support.parameters, origin_support_parameters('XY'))
        self.assertIsNone(support.input_id)
        self.assertEqual(candidate.features[1].id, support.id)
        self.assertEqual(plan.shift, (-3., 2., -4.))
        self.assertEqual(candidate.feature_step(sketch.id).parameters, sketch.parameters)
        self.assertEqual(candidate.body_names[solid.id], graph.body_names[solid.id])
        self.assertEqual(graph.to_data(), original)
        with TemporaryDirectory() as work:
            path = Path(work, 'Fixed XY sketch.fcad')
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), candidate.to_data())
        opened.set_parameters({'length': 7., 'height': 5., 'coincident': 1.})
        self.assertEqual(tuple(opened.results[sketch.id].plane.origin), (0., 0., 0.))
        self.assertAlmostEqual(opened.latest_solid.volume, 70.)

    def test_xz_and_yz_use_the_same_signed_frames_as_historical_create_sketch(self):
        graph, sketch, solid = layout()
        old_local = graph.results[sketch.id].plane.to_local_coords(graph.results[solid.id].center())
        self.assertEqual([choice.name for choice in compatible_redefine_origin_supports(
            graph, sketch.id, allow_reorient=True)], ['XY', 'XZ', 'YZ'])
        for plane, normal in (('XZ', (0., 1., 0.)), ('YZ', (1., 0., 0.))):
            with self.subTest(plane=plane):
                with self.assertRaisesRegex(ValueError, 'required rotation or shift'):
                    redefine_sketch_plane_from_origin(graph, sketch.id, plane)
                plan = redefine_sketch_plane_from_origin(graph, sketch.id, plane, allow_reorient=True)
                target = plan.graph.results[sketch.id].plane
                baseline = cad.Plane(origin=(0., 0., 0.), z_dir=normal)
                self.assertAlmostEqual(plan.tilt, 90.)
                self.assertEqual(tuple(target.z_dir), normal)
                self.assertEqual(tuple(target.x_dir), tuple(baseline.x_dir))
                self.assertEqual(tuple(target.y_dir), tuple(baseline.y_dir))
                actual = target.to_local_coords(plan.graph.results[solid.id].center())
                np.testing.assert_allclose(tuple(old_local), tuple(actual), atol=1e-8)

    def test_reuses_only_an_earlier_fixed_match_and_ignores_parametric_or_later_duplicates(self):
        dynamic = Feature.create('Parameterized coincident plane', 'datum_plane', {'origin': [0, 0, 'coincident']})
        future = Feature.create('Later XY', 'datum_plane', origin_support_parameters('XY'))
        graph, sketch, _ = layout(before=(dynamic,), after=(future,))
        new = redefine_sketch_plane_from_origin(graph, sketch.id, 'XY').graph
        self.assertNotIn(new.feature_step(sketch.id).input_id, (dynamic.id, future.id))
        self.assertEqual(len(new.features), len(graph.features) + 1)
        fixed = Feature.create('Previously authored fixed XY', 'datum_plane', origin_support_parameters('XY'))
        graph, sketch, _ = layout(before=(dynamic, fixed), after=(future,))
        reused = redefine_sketch_plane_from_origin(graph, sketch.id, 'XY').graph
        self.assertEqual(reused.feature_step(sketch.id).input_id, fixed.id)
        self.assertEqual(tuple(step.id for step in reused.features), tuple(step.id for step in graph.features))

    def test_coplanar_opt_in_translates_only_the_origin_and_still_rejects_identity(self):
        offset = Feature.create('Coplanar but shifted datum', 'datum_plane', {'origin': [6., -1., 0.]})
        identical = Feature.create('Duplicate at current origin', 'datum_plane', {'origin': [3., -2., 0.]})
        graph, sketch, solid = layout((3., -2., 0.), before=(offset, identical))
        self.assertEqual(compatible_redefine_planes(graph, sketch.id), ())
        option, = compatible_redefine_planes(graph, sketch.id, allow_coplanar=True)
        self.assertTrue(option.in_plane_shift)
        self.assertEqual(option.identifier, offset.id)
        with self.assertRaisesRegex(ValueError, 'different parallel datum plane'):
            redefine_sketch_plane(graph, sketch.id, offset.id)
        with self.assertRaisesRegex(ValueError, 'different parallel datum plane'):
            redefine_sketch_plane(graph, sketch.id, identical.id, allow_coplanar=True)
        plan = redefine_sketch_plane(graph, sketch.id, offset.id, allow_coplanar=True)
        self.assertTrue(plan.in_plane_shift)
        self.assertEqual(plan.shift, (3., 1., 0.))
        self.assertEqual(plan.tilt, 0.)
        before, after = graph.results[solid.id].center(), plan.graph.results[solid.id].center()
        np.testing.assert_allclose(tuple(after-before), plan.shift, atol=1e-8)
        origin_plan = redefine_sketch_plane_from_origin(graph, sketch.id, 'XY', allow_coplanar=True)
        self.assertTrue(origin_plan.in_plane_shift)
        self.assertEqual(origin_plan.shift, (-3., 2., 0.))

    def test_invalid_or_already_current_origin_cannot_create_unused_datum(self):
        graph, sketch, _ = layout((0., 0., 0.))
        before = graph.to_data()
        for choice in ('FRONT', None, ['XY']):
            with self.subTest(choice=choice), self.assertRaisesRegex(ValueError, 'XY, XZ or YZ'):
                redefine_sketch_plane_from_origin(graph, sketch.id, choice, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'Choose a different origin frame'):
            redefine_sketch_plane_from_origin(graph, sketch.id, 'XY', allow_reorient=True, allow_coplanar=True)
        self.assertEqual(graph.to_data(), before)


class RedefineOriginDialogTest(unittest.TestCase):
    def test_origin_panel_flags_gate_coplanar_and_tilted_choices_without_mutation(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = layout((3., -2., 0.))
        before = graph.to_data()
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.use_origin.isChecked())
        self.assertFalse(dialog.use_face.isChecked())
        self.assertEqual(dialog.plane.count(), 1)
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.allow_coplanar.setChecked(True)
        self.assertEqual(dialog.plane.count(), 2)
        dialog.plane.setCurrentIndex(dialog.plane.findData('origin:XY'))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn('without changing its orientation', dialog.review_label.text())
        self.assertTrue(previews[-1].in_plane_shift)
        dialog.allow_reorient.setChecked(True)
        self.assertEqual(dialog.plane.count(), 4)
        dialog.plane.setCurrentIndex(dialog.plane.findData('origin:XZ'))
        self.assertIn('Fixed origin plane: XZ', dialog.review_label.text())
        self.assertAlmostEqual(previews[-1].tilt, 90.)
        dialog.allow_reorient.setChecked(False)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), before)
        dialog.reject()
        app.processEvents()
        self.assertIsNone(previews[-1])
