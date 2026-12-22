"""Opt-in live redefinition reviews real regenerated profiles and volumes."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def projected_ring(*, tapered=False):
    base = Feature.create('Original XY', 'datum_plane', {})
    tilt = Feature.create('Tilted ninety degrees', 'datum_plane', {
        'origin': [0., 0., 1.], 'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.],
    })
    target = Feature.create('Tilted forty-five degrees', 'datum_plane', {
        'origin': [1., 1., 1.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    circle = Feature.create('Source circle', 'planar_sketch', {
        'points': {'c': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 'r'}],
    }, base.id)
    original = FeatureGraph([base, tilt, target, circle], {'r': 5.})
    link, _ = make_sketch_link('project', 'sketch_curve', circle.id, original.results[circle.id],
                               0, None, cad.Plane.XY, link_id='ring')
    sketch = Feature.create('Linked ring with construction line', 'planar_sketch', {
        'points': {'a': [9., 7.], 'b': [10., 9.]},
        'entities': [{'type': 'line', 'points': ['a', 'b'], 'construction': True}],
        'links': [link],
    }, base.id)
    graph = original.inserting(len(original.features), [sketch])
    extrude = Feature.create('Extrude linked profile', 'extrude', {
        'profile_key': graph.results[sketch.id].profile_keys[0], 'distance': 2.,
        **({'taper': 3.} if tapered else {}),
    }, sketch.id)
    return graph.inserting(len(graph.features), [extrude]), sketch, target, tilt, extrude


class RedefineLiveProjectionTest(TestCase):
    def test_strict_default_refuses_but_opt_in_retains_named_link_and_rebuilds_body(self):
        graph, sketch, target, _, extrude = projected_ring()
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'changes the local projected geometry'):
            redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
        result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(result.reprojected_links, ('ring',))
        self.assertEqual(result.extrusions, (extrude.name,))
        changed = result.graph.results[sketch.id]
        old = graph.results[sketch.id]
        self.assertEqual(changed.profile_keys, old.profile_keys)
        self.assertEqual(graph.body_names[extrude.id], result.graph.body_names[extrude.id])
        self.assertEqual(changed.linked_edges[0][0], old.linked_edges[0][0])
        self.assertEqual(changed.linked_edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        for key in ('a', 'b'):
            np.testing.assert_array_equal(changed.constraint_status.points[key], old.constraint_status.points[key])
        self.assertAlmostEqual(changed.profiles[0].area, math.pi * 25. / math.sqrt(2.))
        review, = result.resized_extrusions
        self.assertAlmostEqual(review.old_volume, math.pi * 50.)
        self.assertAlmostEqual(review.new_volume, math.pi * 50. / math.sqrt(2.))
        self.assertAlmostEqual(result.graph.latest_solid.volume, review.new_volume)
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'TiltedProjection.fcad'
            save_snapshot(path, result.graph.latest_solid, [], [], feature_graph=result.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'r': 7.})
        self.assertAlmostEqual(reopened.latest_solid.volume, math.pi * 98. / math.sqrt(2.))
        self.assertEqual(reopened.results[sketch.id].profile_keys, old.profile_keys)

    def test_collapsed_profile_and_tapered_dependent_refuse_without_changes(self):
        graph, sketch, _, tilt, _ = projected_ring()
        before = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph, sketch.id, tilt.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        graph, sketch, target, _, _ = projected_ring(tapered=True)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'single-profile straight extrusion'):
            redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)

    def test_reprojected_open_line_keeps_named_directed_endpoints(self):
        before = Feature.create('XY', 'datum_plane', {})
        target = Feature.create('New', 'datum_plane', {'origin': [0., 0., 2.], 'normal': [0., 1., 1.]})
        original = Feature.create('Source', 'planar_sketch', {'points': {'a': [1., 2.], 'b': [3., 6.]},
                                                             'entities': [{'type': 'line', 'points': ['a', 'b']}]}, before.id)
        start = FeatureGraph([before, target, original])
        link, _ = make_sketch_link('project', 'sketch_curve', original.id, start.results[original.id],
                                   0, None, cad.Plane.XY, link_id='line')
        draft = Feature.create('Projected', 'planar_sketch', {'entities': [], 'links': [link]}, before.id)
        graph = start.inserting(3, [draft])
        result = redefine_sketch_plane(graph, draft.id, target.id, allow_reorient=True, allow_reproject=True)
        old_name, old_curve = graph.results[draft.id].linked_edges[0]
        new_name, new_curve = result.graph.results[draft.id].linked_edges[0]
        self.assertEqual(old_name, new_name)
        self.assertEqual(new_curve.geom_type, cad.GeomType.LINE)
        plane = result.graph.results[target.id]
        for station in (0., 1.):
            local = plane.to_local_coords(old_curve.position_at(station))
            projected = plane.from_local_coords((local.X, local.Y, 0.))
            np.testing.assert_allclose(tuple(new_curve.position_at(station)), tuple(projected), atol=1.e-8)
        self.assertFalse(result.resized_extrusions)
        self.assertEqual(result.reprojected_links, ('line',))

    def test_linked_point_can_move_without_changing_named_native_points(self):
        support = Feature.create('Original', 'datum_plane', {})
        target = Feature.create('Offset local frame', 'datum_plane', {'origin': [7., 2., 4.]})
        box = Feature.create('Source solid', 'primitive', {
            'type': 'box', 'dimensions': [5., 8., 4.], 'position': [-10., 4., 0.],
        })
        graph = FeatureGraph([support, target, box])
        point = graph.latest_solid.vertices()[0].center()
        link, _ = make_sketch_link('project', 'vertex', box.id, graph.latest_solid,
                                   0, graph.body_names[box.id], graph.results[support.id], link_id='vertex')
        sketch = Feature.create('Vertex reference', 'planar_sketch', {
            'points': {'mark': [9., -5.]}, 'entities': [], 'links': [link],
        }, support.id)
        draft = graph.inserting(len(graph.features), [sketch])
        result = redefine_sketch_plane(draft, sketch.id, target.id, allow_reproject=True)
        changed = result.graph.results[sketch.id]
        point_on_plane, = changed.linked_points
        np.testing.assert_allclose(tuple(point_on_plane), (point.X, point.Y, 4.), atol=1.e-8)
        np.testing.assert_allclose(changed.constraint_status.points['mark'], [9., -5.], atol=1.e-8)
        self.assertEqual(result.reprojected_links, ('vertex',))
        self.assertFalse(result.resized_extrusions)

    def test_dialog_requires_opt_in_and_displays_volume_change_before_commit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _, _ = projected_ring()
        before = graph.to_data()
        reviewed = []
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=reviewed.append)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.allow_reproject.isChecked())
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIsNone(reviewed[-1])
        dialog.allow_reproject.setChecked(True)
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIs(reviewed[-1], dialog.plan)
        self.assertIn('live links were reprojected', dialog.review_label.text())
        self.assertIn('157.08 → 111.072 mm³', dialog.review_label.text())
        dialog.preview_enabled.setChecked(False)
        self.assertIsNone(reviewed[-1])
        dialog.allow_reproject.setChecked(False)
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.reject()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        self.assertEqual(graph.to_data(), before)
        app.processEvents()
