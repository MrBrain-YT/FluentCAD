"""Coaxial round supports yield certified circular sections, not splines."""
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
from UI.model.exact_coaxial_round_section import (
    COAXIAL_ROUND_ARCHIVE, COAXIAL_ROUND_SECTION, exact_coaxial_round_sections, valid_circular_section_roles,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.round_surface_support import support_of
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_cylinder_rail_section import cylinder_face, selection
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def round_side(body, kind):
    face, = [face for face in body.faces() if face.geom_type == kind]
    return face


class ExactCoaxialRoundSectionTest(unittest.TestCase):
    def test_sphere_cylinder_produces_two_exact_spatial_circles(self):
        cylinder = cylinder_face(0., -5., 10.)
        sphere = round_side(cad.Solid.make_sphere(6., cad.Plane.XY, -55., 55.), cad.GeomType.SPHERE)
        sections = exact_coaxial_round_sections(cylinder, sphere)
        self.assertEqual([item.role for item in sections], ['lower:1', 'upper:1'])
        for item, sign in zip(sections, (-1, 1), strict=True):
            edge = item.edge
            self.assertTrue(edge.is_closed)
            self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
            self.assertAlmostEqual(edge.radius, 5.)
            np.testing.assert_allclose(tuple(edge.arc_center), (0., 0., sign*math.sqrt(11.)), atol=1e-8)
            for t in (0., .23, .79):
                p = edge.position_at(t)
                self.assertAlmostEqual(p.length, 6.)
                self.assertAlmostEqual(math.hypot(p.X, p.Y), 5.)

    def test_finite_angular_trim_keeps_one_exact_seam_crossing_arc(self):
        # A partial cylinder spans across the first cone's periodic U seam.
        first = round_side(cad.Solid.make_cone(7., 3., 10.), cad.GeomType.CONE)
        second = cylinder_face(0., 0., 10., angle=120., x_dir=(.5, -math.sqrt(3.)/2., 0.))
        arc, = exact_coaxial_round_sections(first, second)
        self.assertEqual(arc.role, 'lower:1')
        self.assertFalse(arc.edge.is_closed)
        self.assertEqual(arc.edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(arc.edge.length, 5. * math.radians(120.), places=7)
        np.testing.assert_allclose(tuple(arc.edge.arc_center), (0., 0., 5.), atol=1e-8)
        middle = arc.edge.position_at(.5)
        np.testing.assert_allclose(tuple(middle), (5., 0., 5.), atol=1e-8)
        expected = support_of(first)
        self.assertAlmostEqual(expected.radius(expected.station(middle)), arc.edge.radius)

    def test_a_finite_span_can_keep_only_one_of_two_analytic_roots(self):
        sphere = round_side(cad.Solid.make_sphere(6., cad.Plane.XY, -60., 60.), cad.GeomType.SPHERE)
        cylinder = cylinder_face(0., 1., 5.)
        section, = exact_coaxial_round_sections(cylinder, sphere)
        self.assertEqual(section.role, 'upper:1')
        self.assertAlmostEqual(section.edge.arc_center.Z, math.sqrt(11.))
        self.assertTrue(valid_circular_section_roles(['upper:1', 'upper:2']))
        self.assertFalse(valid_circular_section_roles(['upper:1', 'lower:1']))
        self.assertFalse(valid_circular_section_roles(['single:1', 'upper:1']))

    def test_coincident_tangent_and_noncoaxial_are_not_native_circle_sections(self):
        cylinder = cylinder_face(0., -5., 10.)
        tangent = round_side(cad.Solid.make_sphere(5., cad.Plane.XY, -60., 60.), cad.GeomType.SPHERE)
        for face, message in (
                (cylinder_face(0., -4., 8.), 'Coincident'),
                (cylinder_face(1., -4., 8.), 'common axis'),
                (tangent, 'disjoint or tangent'),
                (cylinder_face(0., 20., 4.), 'common axial span'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_coaxial_round_sections(cylinder, face)

    def test_sphere_pair_uses_physical_center_line_not_either_chart_axis(self):
        first = round_side(cad.Solid.make_sphere(5., cad.Plane.XY), cad.GeomType.SPHERE)
        center = cad.Vector(3., 4., 0.)
        tilted = cad.Plane(center, x_dir=(1., 0., 0.), z_dir=(0., 1., 2.))
        second = round_side(cad.Solid.make_sphere(4., tilted), cad.GeomType.SPHERE)
        section, = exact_coaxial_round_sections(first, second)
        normal = center.normalized()
        offset = (25.-16.+25.)/10.
        self.assertEqual(section.role, 'single:1')
        self.assertTrue(section.edge.is_closed)
        self.assertAlmostEqual(section.edge.radius, math.sqrt(25.-offset*offset))
        np.testing.assert_allclose(tuple(section.edge.arc_center), tuple(normal*offset), atol=1e-8)
        for t in (0., .3, .7):
            point = section.edge.position_at(t)
            self.assertAlmostEqual(point.length, 5.)
            self.assertAlmostEqual((point-center).length, 4.)
        with self.assertRaisesRegex(ValueError, 'Concentric spheres'):
            exact_coaxial_round_sections(first, first)

    def test_rotated_spherical_chart_is_still_trimmed_in_its_original_frame(self):
        cylinder = cylinder_face(0., -5., 10.)
        chart = cad.Plane((0., 0., 0.), z_dir=(1., 0., 0.))
        sphere = round_side(cad.Solid.make_sphere(6., chart, -30., 30.), cad.GeomType.SPHERE)
        arcs = exact_coaxial_round_sections(cylinder, sphere)
        self.assertEqual([arc.role for arc in arcs], ['lower:1', 'lower:2', 'upper:1', 'upper:2'])
        for arc in arcs:
            self.assertFalse(arc.edge.is_closed)
            self.assertAlmostEqual(arc.edge.length, 5.*(math.pi-2.*math.acos(3./5.)), places=7)
            points = [arc.edge.position_at(t) for t in (0., .2, .5, .8, 1.)]
            self.assertTrue(all(abs(p.X) <= 3.+1e-7 for p in points))
            self.assertAlmostEqual(abs(arc.edge.arc_center.Z), math.sqrt(11.))


def fixture():
    first = _frozen(cad.Solid.make_cylinder(5., 20., cad.Plane((0., 0., -10.))))
    second = group_fixture.round_support('sphere', [6.], (0., 0., 'rise'))
    plane = Feature.create('Receiving sketch plane', 'datum_plane', {})
    sketch = Feature.create('Section', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([first, second, plane, sketch], {'rise': '1 mm'})
    return graph, first, second, sketch


def second_selection(graph, second):
    support = graph.results[second.id]
    index = next(i for i, face in enumerate(support.faces()) if face.geom_type == cad.GeomType.SPHERE)
    return second.id, support, graph.body_names[second.id], index


class LinkedCoaxialRoundSectionTest(unittest.TestCase):
    def test_round_identity_and_circle_span_survive_replay_and_snapshot(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(
            *selection(graph, first), *second_selection(graph, second), exact_coaxial=True)
        self.assertEqual(link['direction_mode'], COAXIAL_ROUND_SECTION)
        self.assertEqual(link['section_roles'], ['lower:1', 'upper:1'])
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['CIRCLE']}] * 2)
        self.assertTrue(all(edge.is_closed for _, edge in geometry.edges))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'rise': '-2 mm'})
        changed = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in changed], [name for name, _ in geometry.edges])
        for (_, circle), sign in zip(changed, (-1, 1), strict=True):
            np.testing.assert_allclose(tuple(circle.arc_center), (0., 0., -2.+sign*math.sqrt(11.)), atol=1e-8)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Exact coaxial section.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], COAXIAL_ROUND_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': 96})
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_native_panel_previews_both_exact_circular_sections_before_apply(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, manager)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        checkbox = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCoaxialRound')
        self.assertIsNotNone(checkbox)
        self.assertIsNone(panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderRails'))
        checkbox.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: second_selection(graph, second)[3]
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], COAXIAL_ROUND_SECTION)
        self.assertEqual(len(session.review_rows), 2)
        self.assertTrue(all(row.closed for row in session.review_rows))
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Lower circular section 1', 'Upper circular section 1'])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
