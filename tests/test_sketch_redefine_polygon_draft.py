"""Reproject a reviewed independent polygon draft without relaxing body proof."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.reprojected_polygon_draft import PolygonDraft, drafted_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_plane_reprojection import review_resized_extrusion
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def projected_blocks(*, angle='6 deg', span='5 mm', tilt=45., negative_distance=False):
    base = Feature.create('Original XY', 'datum_plane', {})
    radians = math.radians(tilt)
    target = Feature.create('Tilted source frame', 'datum_plane', {
        'origin': [0., 1., 3.], 'x_dir': [1., 0., 0.],
        'normal': [0., math.sin(radians), math.cos(radians)],
    })
    points, entities = {}, []
    for side, center in (('left', -9.), ('right', 10.)):
        width, depth = (8., 4.) if side == 'left' else (6., 6.)
        names = [f'{side}{i}' for i in range(4)]
        for name, (x, y) in zip(names, ((-width / 2., -depth / 2.), (width / 2., -depth / 2.),
                                        (width / 2., depth / 2.), (-width / 2., depth / 2.)), strict=True):
            points[name] = [center + x, y]
        entities.append({'type': 'line', 'points': [*names, names[0]]})
    source = Feature.create('Two named source outlines', 'planar_sketch',
                            {'points': points, 'entities': entities}, base.id)
    parent = FeatureGraph([base, target, source], {'draftAngle': angle, 'depth': span, 'shift': '1.5 mm'})
    links = [make_sketch_link('project', 'sketch_curve', source.id, parent.results[source.id],
                             i, None, parent.results[base.id], link_id=f'edge{i}')[0] for i in range(8)]
    sketch = Feature.create('Live linked outlines', 'planar_sketch', {'entities': [], 'links': links}, base.id)
    graph = parent.inserting(len(parent.features), [sketch])
    profiles = [{'profile_key': key} for key in graph.results[sketch.id].profile_keys]
    extrusion = Feature.create('Fixed-distance polygon draft', 'extrude', {
        'distance': '-depth' if negative_distance else 'depth', 'taper': 'draftAngle', 'offset': 'shift',
        'profiles': profiles,
    }, sketch.id)
    return graph.inserting(len(graph.features), [extrusion]), sketch, target, extrusion


def rectangle_volume(width, length, depth, angle):
    inset = abs(depth) * math.tan(math.radians(angle))
    start = width * length
    middle = (width - inset) * (length - inset)
    end = (width - 2. * inset) * (length - 2. * inset)
    return abs(depth) * (start + 4. * middle + end) / 6.


class PolygonDraftGeometryTest(unittest.TestCase):
    def test_independent_convex_reference_matches_inward_and_outward_kernel_draft_at_signed_extent(self):
        for depth, angle in ((5., 6.), (5., -6.), (-5., 6.), (-5., -6.)):
            with self.subTest(depth=depth, angle=angle):
                plane = cad.Plane(origin=(7., -4., 13.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
                source = cad.Face.make_rect(8., 5., plane)
                draft = PolygonDraft(1.3, depth, angle)
                reference = drafted_reference(source, plane, draft)
                actual = cad.extrude(source.translate(plane.z_dir * 1.3), amount=depth,
                                     dir=tuple(plane.z_dir), taper=angle).solids()[0]
                self.assertAlmostEqual(reference.volume, rectangle_volume(8., 5., depth, angle), places=8)
                self.assertAlmostEqual(_overlap(actual, reference, 'volume'), reference.volume, places=8)
                self.assertEqual(len(reference.faces()), 6)
                bounds = plane.to_local_coords(reference).bounding_box()
                for actual_end, expected in zip((bounds.min.Z, bounds.max.Z), draft.span, strict=True):
                    self.assertAlmostEqual(actual_end, expected, places=7)

    def test_very_large_inward_draft_refuses_inverted_or_disappearing_cap(self):
        source = cad.Face.make_rect(8., 2.)
        with self.assertRaisesRegex(ValueError, 'lose a complete cap or side wall'):
            drafted_reference(source, cad.Plane.XY, PolygonDraft(0., 6., 15.))

    def test_triangular_reference_and_same_volume_shifted_or_reordered_body_rejected(self):
        vertices = [(-12., -2., 0.), (-6., -1., 0.), (-10., 4., 0.)]
        first = cad.Face(cad.Wire.make_polygon(vertices, close=True))
        second = cad.Face.make_rect(7., 4., cad.Plane(origin=(8., 0., 0.)))
        recipe = PolygonDraft(.7, 4., 8.)
        a, b = [drafted_reference(face, cad.Plane.XY, recipe) for face in (first, second)]
        self.assertEqual(len(a.faces()), 5)
        step = Feature.create('Reviewed draft', 'extrude', {'distance': 4., 'offset': .7, 'taper': 8.})
        pairs = (('triangle', first, first), ('rectangle', second, second))
        arguments = (pairs, cad.Plane.XY, cad.Plane.XY, _overlap)
        result = review_resized_extrusion(step, (a, b), (a, b), *arguments)
        self.assertEqual(tuple(row.position for row in result.bodies), (1, 2))
        with self.assertRaisesRegex(ValueError, 'different extrusion body identity'):
            review_resized_extrusion(step, (a, b), (b, a), *arguments)
        with self.assertRaisesRegex(ValueError, 'separate exact extrusion bodies'):
            review_resized_extrusion(step, (a, b), (a.translate((.4, 0., 0.)), b), *arguments)


class PolygonDraftRedefinitionTest(unittest.TestCase):
    def test_redefine_reviews_two_named_drafts_with_signed_offset_and_roundtrip(self):
        graph, sketch, target, extrude = projected_blocks(angle='-6 deg', negative_distance=True)
        before = graph.to_data()
        self.assertEqual(len(graph.results[extrude.id].solids()), 2)
        result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(result.graph.feature_step(extrude.id), extrude)
        self.assertEqual(result.graph.body_names[extrude.id], graph.body_names[extrude.id])
        self.assertEqual(result.graph.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        entry, = result.resized_extrusions
        self.assertCountEqual(result.reprojected_links, tuple(f'edge{i}' for i in range(8)))
        self.assertEqual(len(entry.bodies), 2)
        self.assertAlmostEqual(entry.old_volume, sum(rectangle_volume(w, l, 5., -6.) for w, l in ((8., 4.), (6., 6.))))
        self.assertAlmostEqual(entry.new_volume, sum(rectangle_volume(w, l / math.sqrt(2.), 5., -6.)
                                                      for w, l in ((8., 4.), (6., 6.))))
        for row in entry.bodies:
            self.assertAlmostEqual(row.span[0], -3.5, places=7)
            self.assertAlmostEqual(row.span[1], 1.5, places=7)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Two drafts on a moved plane.fcad')
            save_snapshot(file, result.graph.latest_solid, [], [], feature_graph=result.graph)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.set_parameters({**loaded.parameters, 'draftAngle': '9 deg'})
            self.assertEqual(loaded.body_names[extrude.id], graph.body_names[extrude.id])
            self.assertAlmostEqual(loaded.results[extrude.id].volume,
                                   sum(rectangle_volume(w, l / math.sqrt(2.), 5., 9.) for w, l in ((8., 4.), (6., 6.))))

    def test_new_thin_projection_cannot_keep_a_collapsed_draft(self):
        graph, sketch, target, _ = projected_blocks(angle='18 deg', span='4 mm', tilt=67.)
        before = graph.to_data()
        with self.assertRaises((ValueError, RuntimeError)):
            redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)

    def test_dialog_previews_reviewed_volume_before_accept_and_cancel_keeps_original(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _ = projected_blocks()
        before = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.reject)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertFalse(panel.confirm.isEnabled())
        panel.allow_reproject.setChecked(True)
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIs(previews[-1], panel.plan)
        self.assertIn('mm³', panel.review_label.text())
        self.assertIn('Draft preserved: 6°.', panel.review_label.text())
        self.assertEqual(len(panel.plan.resized_extrusions[0].bodies), 2)
        panel.preview_enabled.setChecked(False)
        self.assertIsNone(previews[-1])
        panel.reject()
        self.assertEqual(graph.to_data(), before)

    def test_dialog_recovers_invalid_world_space_draft_without_relaxing_the_review(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _ = projected_blocks()
        before = graph.to_data()
        native_extrude = cad.extrude
        tilted_attempts = []
        local_caps = []

        def extrude(profile, *args, **kwargs):
            direction = kwargs.get('dir')
            if kwargs.get('taper') and direction is not None:
                if abs(direction[1]) > .5 and abs(direction[2]) > .5:
                    tilted_attempts.append(profile.area)
                    return cad.Part()
                if tuple(direction) == (0., 0., 1.):
                    local_caps.append((profile.center().Z, profile.normal_at().Z))
            return native_extrude(profile, *args, **kwargs)

        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.reject)
        with patch('UI.model.solid_operations.cad.extrude', side_effect=extrude):
            panel.allow_reorient.setChecked(True)
            panel.plane.setCurrentIndex(panel.plane.findData(target.id))
            self.assertFalse(panel.confirm.isEnabled())
            tilted_attempts.clear()
            local_caps.clear()
            panel.allow_reproject.setChecked(True)
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertEqual(len(tilted_attempts), 2)
        # Replay may also check the existing XY draft. Inspect the two
        # normalized retry caps, rather than assuming a global run count.
        retried_normals = [normal for z, normal in local_caps if abs(z) < 1.e-7]
        self.assertEqual(retried_normals, [-1., -1.])
        self.assertIs(previews[-1], panel.plan)
        review, = panel.plan.resized_extrusions
        self.assertAlmostEqual(review.new_volume, sum(
            rectangle_volume(width, length / math.sqrt(2.), 5., 6.)
            for width, length in ((8., 4.), (6., 6.))))
        self.assertEqual(len(review.bodies), 2)
        for body in review.bodies:
            self.assertAlmostEqual(body.span[0], 1.5)
            self.assertAlmostEqual(body.span[1], 6.5)
        panel.reject()
        self.assertEqual(graph.to_data(), before)
