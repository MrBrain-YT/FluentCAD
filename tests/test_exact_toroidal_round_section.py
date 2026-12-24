"""Verify exact circular intersections at valid toroidal meridian roots."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_toroidal_round_section import (
    TOROIDAL_ROUND_ARCHIVE, TOROIDAL_ROUND_SECTION, exact_toroidal_round_sections, valid_toroidal_section_roles,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_coaxial_round_section import round_side
from test_exact_cylinder_rail_section import cylinder_face
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def torus_face(major=6., minor=2., z=0., *, angle=360., rotation=0., x=0.):
    a = math.radians(rotation)
    plane = cad.Plane((x, 0., z), z_dir=(0., 0., 1.), x_dir=(math.cos(a), math.sin(a), 0.))
    return round_side(cad.Solid.make_torus(major, minor, plane, major_angle=angle), cad.GeomType.TORUS)


def assert_round_position(test, circle, radius, z):
    test.assertEqual(circle.geom_type, cad.GeomType.CIRCLE)
    test.assertAlmostEqual(circle.radius, radius, places=8)
    np.testing.assert_allclose(tuple(circle.arc_center), (0., 0., z), atol=1e-8)


class ExactToroidalRoundSectionTest(unittest.TestCase):
    def test_torus_cylinder_keeps_both_extremal_circles_on_original_native_faces(self):
        ring = torus_face()
        cylinder = cylinder_face(0., -5., 10., 6.)
        for faces in ((ring, cylinder), (cylinder, ring)):
            roots = exact_toroidal_round_sections(*faces)
            self.assertEqual([root.role for root in roots], ['lower:1', 'upper:1'])
            for root, station in zip(roots, (-2., 2.), strict=True):
                self.assertTrue(root.edge.is_closed)
                assert_round_position(self, root.edge, 6., station)

    def test_cone_torus_roots_are_exact_and_keep_the_actual_partial_angular_trim(self):
        ring = torus_face(angle=120., rotation=-60.)
        cone = round_side(cad.Solid.make_cone(7.5, 4.5, 10., cad.Plane((0., 0., -5.))), cad.GeomType.CONE)
        roots = exact_toroidal_round_sections(ring, cone)
        self.assertEqual([root.role for root in roots], ['lower:1', 'upper:1'])
        offset = 2./math.sqrt(1.+.3**2)
        for root, z in zip(roots, (-offset, offset), strict=True):
            radius = 6.-.3*z
            assert_round_position(self, root.edge, radius, z)
            self.assertFalse(root.edge.is_closed)
            self.assertAlmostEqual(root.edge.length, radius * math.radians(120.), places=7)
            np.testing.assert_allclose(tuple(root.edge.position_at(.5)), (radius, 0., z), atol=1e-8)

    def test_two_ring_tori_can_keep_two_distinct_circles_at_the_same_station(self):
        first, second = torus_face(), torus_face(z=3.)
        sections = exact_toroidal_round_sections(first, second)
        self.assertEqual([root.role for root in sections], ['meridian-negative:1', 'meridian-positive:1'])
        for root, radius in zip(sections, (6.+math.sqrt(1.75), 6.-math.sqrt(1.75)), strict=True):
            assert_round_position(self, root.edge, radius, 1.5)
        self.assertTrue(valid_toroidal_section_roles([root.role for root in sections]))
        self.assertFalse(valid_toroidal_section_roles(['lower:1', 'meridian-positive:1']))

    def test_torus_sphere_uses_center_and_original_chart_trim(self):
        ring = torus_face()
        plane = cad.Plane((0., 0., 0.), z_dir=(1., 0., 0.))
        ball = round_side(cad.Solid.make_sphere(6., plane), cad.GeomType.SPHERE)
        sections = exact_toroidal_round_sections(ring, ball)
        radius = 68./12.
        height = math.sqrt(36.-radius**2)
        for root, station in zip(sections, (height, -height), strict=True):
            assert_round_position(self, root.edge, radius, station)
            self.assertTrue(root.edge.is_closed)
            point = root.edge.position_at(.3)
            self.assertAlmostEqual(point.length, 6.)
            self.assertAlmostEqual(math.hypot(math.hypot(point.X, point.Y)-6., point.Z), 2.)

    def test_rejects_meridian_tangency_displacement_and_no_axial_overlap(self):
        ring = torus_face()
        for face, message in (
                (cylinder_face(0., -5., 10., 8.), 'disjoint from or tangent'),
                (torus_face(x=2.), 'common axis'),
                (torus_face(z=10.), 'bounded common axial span'),
                (torus_face(z=0.), 'do not cross transversely'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_toroidal_round_sections(ring, face)


def selection(graph, feature, kind):
    support = graph.results[feature.id]
    index = next(i for i, face in enumerate(support.faces()) if face.geom_type == kind)
    return feature.id, support, graph.body_names[feature.id], index


def fixture():
    first = _frozen(cad.Solid.make_torus(6., 2.))
    second = group_fixture.round_support('sphere', [6.], (0., 0., 'rise'))
    plane = Feature.create('Receiving sketch plane', 'datum_plane', {})
    sketch = Feature.create('Toroidal section', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, second, plane, sketch], {'rise': '0 mm'}), first, second, sketch


class LinkedToroidalSectionTest(unittest.TestCase):
    def test_exact_toroidal_link_replays_then_keeps_cached_branches_if_source_leaves(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(
            *selection(graph, first, cad.GeomType.TORUS), *selection(graph, second, cad.GeomType.SPHERE), exact_toroidal=True)
        self.assertEqual(link['direction_mode'], TOROIDAL_ROUND_SECTION)
        self.assertEqual(link['section_roles'], ['meridian-negative:1', 'meridian-positive:1'])
        self.assertTrue(all(edge.is_closed for _, edge in geometry.edges))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'rise': '1 mm'})
        changed = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in changed], [name for name, _ in geometry.edges])
        for (_, circle), (_, before) in zip(changed, geometry.edges, strict=True):
            self.assertNotAlmostEqual(circle.arc_center.Z, before.arc_center.Z)
            p = circle.position_at(.43)
            self.assertAlmostEqual((p-cad.Vector(0., 0., 1.)).length, 6.)
            self.assertAlmostEqual(math.hypot(math.hypot(p.X, p.Y)-6., p.Z), 2.)
        graph.set_parameters({'rise': '20 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(changed, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Exact toroidal section.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], TOROIDAL_ROUND_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': 96})
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_named_toroidal_branches_preview_before_the_real_panel_commits(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, manager)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        choice = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactToroidalRound')
        self.assertIsNotNone(choice)
        choice.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: selection(graph, first, cad.GeomType.TORUS)[3]
        session._picked_target = lambda: selection(graph, second, cad.GeomType.SPHERE)[3]
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], TOROIDAL_ROUND_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Meridian branch A, arc 1', 'Meridian branch B, arc 1'])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
