"""Finite native conic-rail intersections, reviewed identity, and archive replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_conic_rail_section import (
    CONIC_RAIL_ARCHIVE, CONIC_RAIL_SECTION, exact_conic_rails, valid_conic_rail_roles,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_cylinder_rail_section import cylinder_face, spans
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def stock(a=6., b=3., origin=(0., 0., 0.), height=7., x=(1., 0., 0.), travel=None):
    plane = cad.Plane(origin, x_dir=x)
    edge = cad.Edge.make_ellipse(a, b, plane=plane)
    return cad.Solid.extrude(cad.Face(cad.Wire(edge)), travel if travel is not None else (0., 0., height))


def wall(shape):
    result, = [face for face in shape.faces() if face.geom_type == cad.GeomType.EXTRUSION]
    return result


class ExactConicRailsTest(unittest.TestCase):
    def test_four_crossings_keep_real_straight_segments_and_stable_order(self):
        first = wall(stock())
        second = wall(stock(origin=(0., 0., 8.), height=-6., x=(0., 1., 0.)))
        rails = exact_conic_rails(first, second)
        self.assertEqual(spans(rails), [(role, 2., 7.) for role in (
            'q2-enter:1', 'q2-exit:1', 'q4-enter:1', 'q4-exit:1')])
        self.assertTrue(valid_conic_rail_roles([rail.role for rail in rails]))
        self.assertFalse(valid_conic_rail_roles([rail.role for rail in reversed(rails)]))
        signs = set()
        for rail in rails:
            self.assertEqual(rail.edge.geom_type, cad.GeomType.LINE)
            for fraction in (0., .2, .5, 1.):
                point = rail.edge.position_at(fraction)
                self.assertAlmostEqual((point.X/6.)**2 + (point.Y/3.)**2, 1., places=9)
                self.assertAlmostEqual((point.X/3.)**2 + (point.Y/6.)**2, 1., places=9)
                self.assertAlmostEqual(point.Z, 2. + 5.*fraction)
            midpoint = rail.edge.position_at(.5)
            signs.add((math.copysign(1., midpoint.X), math.copysign(1., midpoint.Y)))
        self.assertEqual(signs, {(-1., -1.), (-1., 1.), (1., -1.), (1., 1.)})

    def test_mixed_circle_and_ellipse_retains_cylinder_sector_trim(self):
        ellipse = wall(stock())
        circle = cylinder_face(5., 1., 4., 3., angle=180.)
        rails = exact_conic_rails(ellipse, circle)
        self.assertEqual(len(rails), 1)
        p = rails[0].edge.position_at(.5)
        self.assertGreater(p.Y, 0.)
        self.assertAlmostEqual(p.Z, 3.)
        self.assertAlmostEqual((p.X/6.)**2 + (p.Y/3.)**2, 1.)
        self.assertAlmostEqual((p.X-5.)**2 + p.Y**2, 9.)
        self.assertAlmostEqual(rails[0].edge.length, 4.)
        reversed_roles = exact_conic_rails(circle, ellipse)
        self.assertEqual(len(reversed_roles), 1)
        self.assertAlmostEqual((reversed_roles[0].edge.position_at(.5) - p).length, 0.)

    def test_shared_rigid_rotation_preserves_review_roles_and_exact_lengths(self):
        first = wall(stock())
        second = wall(stock(4., 2., (3., 0., 1.), 5.))
        original = exact_conic_rails(first, second)
        axis = cad.Axis((1., 2., -2.), (1., 1., 1.))
        shift = cad.Vector(3., -7., 2.)
        def moved(shape):
            return shape.rotate(axis, 57.).translate(shift)

        transformed = exact_conic_rails(moved(first), moved(second))
        for before, after in zip(original, transformed, strict=True):
            self.assertEqual(before.role, after.role)
            self.assertAlmostEqual(before.edge.length, after.edge.length)
            expected = moved(before.edge)
            for fraction in (0., .3, 1.):
                self.assertLess((expected.position_at(fraction) - after.edge.position_at(fraction)).length, 1.e-7)

    def test_hole_splits_only_the_intersected_generator(self):
        notch = cad.Solid.make_box(2., 2., 2., cad.Plane((4., 1., 3.)))
        first = wall(stock(height=9.).cut(notch))
        second = wall(stock(4., 2., (3., 0., 1.), 7.))
        self.assertEqual(len(first.inner_wires()), 1)
        self.assertEqual(spans(exact_conic_rails(first, second)), [
            ('q1-enter:1', 1., 8.), ('q1-exit:1', 1., 3.), ('q1-exit:2', 5., 8.)])

    def test_off_axis_profiles_are_rejected_instead_of_fitted(self):
        base = wall(stock())
        cases = (
            (base, 'isolated transverse crossings'),
            (wall(stock(4., 2., (10., 0., 0.))), 'isolated transverse crossings'),
            (wall(stock(origin=(0., 0., 9.))), 'no common axial window'),
            (wall(stock(travel=(1., 0., 7.))), 'perpendicular to its extrusion'),
            (cylinder_face(normal=(0., 1., 0.)), 'require parallel extrusion directions'),
        )
        for other, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic), self.assertRaisesRegex(ValueError, diagnostic):
                exact_conic_rails(base, other)
        with self.assertRaisesRegex(ValueError, 'both walls have circular'):
            exact_conic_rails(cylinder_face(), cylinder_face(5.))


def fixture():
    first = _frozen(stock())
    source = _frozen(stock(4., 2., (3., 0., 1.)))
    second = Feature.create('Slide the second wall', 'move', {'translation': ['shift', 0., 0.]}, source.id)
    plane = Feature.create('Section sketch plane', 'datum_plane', {})
    sketch = Feature.create('Conic wall sections', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, source, second, plane, sketch], {'shift': '0 mm'}), first, second, sketch


def selection(graph, feature):
    shape = graph.results[feature.id]
    index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.EXTRUSION)
    return feature.id, shape, graph.body_names[feature.id], index


class LinkedConicRailsTest(unittest.TestCase):
    def test_live_update_and_lost_cache_roundtrip_with_explicit_archive_gate(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(
            *selection(graph, first), *selection(graph, second), exact_conic=True)
        self.assertEqual(link['direction_mode'], CONIC_RAIL_SECTION)
        self.assertEqual(link['section_roles'], ['q1-enter:1', 'q1-exit:1'])
        self.assertTrue(geometry.spatial)
        swapped = {**link, 'section_roles': list(reversed(link['section_roles']))}
        with self.assertRaisesRegex(ValueError, 'ordered straight rail identities'):
            validate_surface_projection(swapped)
        with self.assertRaisesRegex(ValueError, 'Choose one exact face section mode'):
            make_face_pair_intersection(*selection(graph, first), *selection(graph, second),
                                        exact_conic=True, exact_cross=True)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.2 mm'})
        valid = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in valid], [name for name, _ in geometry.edges])
        self.assertNotAlmostEqual(valid[0][1].position_at(.5).X, geometry.edges[0][1].position_at(.5).X)
        graph.set_parameters({'shift': '8 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(valid, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Conic wall rails.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], CONIC_RAIL_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': CONIC_RAIL_ARCHIVE - 1})
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_panel_labels_native_generator_identity_and_commits_as_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactConicRails')
        spline = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactExtrusions')
        self.assertIsNotNone(exact)
        spline.setChecked(True)
        self.assertFalse(exact.isEnabled())
        spline.setChecked(False)
        exact.setChecked(True)
        self.assertFalse(spline.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CONIC_RAIL_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 2)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'Entry rail 1, sector 1')
        self.assertEqual(review.rows.topLevelItem(1).text(0), 'Exit rail 1, sector 1')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 2)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
