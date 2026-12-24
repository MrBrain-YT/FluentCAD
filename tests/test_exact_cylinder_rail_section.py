"""Verify exact parallel-cylinder generators and finite native trims."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_cylinder_rail_section import CYLINDER_RAIL_ARCHIVE, CYLINDER_RAIL_SECTION, exact_cylinder_rails
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.round_surface_support import support_of
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def cylinder_face(x=0., z=0., height=10., radius=5., angle=360., *, normal=(0., 0., 1.), x_dir=(1., 0., 0.)):
    plane = cad.Plane((x, 0., z), z_dir=normal, x_dir=x_dir)
    cylinder = cad.Solid.make_cylinder(radius, height, plane, angle)
    face, = [item for item in cylinder.faces() if item.geom_type == cad.GeomType.CYLINDER]
    return face


def spans(rails):
    return [(rail.role, *[round(rail.edge.position_at(t).Z, 6) for t in (0., 1.)]) for rail in rails]


class ExactCylinderRailTest(unittest.TestCase):
    def test_exact_native_generators_on_opposed_axis_orientation(self):
        first = cylinder_face()
        second = cylinder_face(6., 8., 6., normal=(0., 0., -1.))
        rails = exact_cylinder_rails(first, second)
        self.assertEqual(spans(rails), [('negative:1', 2., 8.), ('positive:1', 2., 8.)])
        for expected_y, rail in zip((-4., 4.), rails, strict=True):
            self.assertEqual(rail.edge.geom_type, cad.GeomType.LINE)
            self.assertAlmostEqual(rail.edge.length, 6.)
            for station in (0., .2, .5, 1.):
                point = rail.edge.position_at(station)
                np.testing.assert_allclose((point.X, point.Y), (3., expected_y), atol=1e-8)
                for face in (first, second):
                    model = support_of(face)
                    radial = point - model.point(model.station(point))
                    self.assertAlmostEqual(radial.length, model.base_radius, places=8)

    def test_native_trim_hole_splits_only_one_analytic_generator(self):
        stock = cad.Solid.make_cylinder(5., 10.)
        notch = cad.Solid.make_box(2., 2., 2., cad.Plane((2., 3., 3.)))
        drilled = stock.cut(notch)
        first, = [face for face in drilled.faces() if face.geom_type == cad.GeomType.CYLINDER]
        self.assertEqual(len(first.inner_wires()), 1)
        second = cylinder_face(6., 1., 8.)
        rails = exact_cylinder_rails(first, second)
        self.assertEqual(spans(rails), [('negative:1', 1., 9.), ('positive:1', 1., 3.), ('positive:2', 5., 9.)])
        self.assertTrue(all(rail.edge.geom_type == cad.GeomType.LINE for rail in rails))

    def test_seam_is_not_a_physical_trim_and_sector_removes_other_branch(self):
        second = cylinder_face(6.)
        seam = cylinder_face(x_dir=(3., 4., 0.))
        rails = exact_cylinder_rails(seam, second)
        self.assertEqual(spans(rails), [('negative:1', 0., 10.), ('positive:1', 0., 10.)])
        half = cylinder_face(angle=180.)
        rails = exact_cylinder_rails(half, second)
        self.assertEqual(spans(rails), [('positive:1', 0., 10.)])

    def test_tangent_skew_disjoint_and_unbounded_branches_fail_closed(self):
        first = cylinder_face()
        for other, message in (
                (cylinder_face(10.), 'cross transversely'),
                (cylinder_face(12.), 'cross transversely'),
                (cylinder_face(), 'cross transversely'),
                (cylinder_face(6., 20.), 'common axial span'),
                (cylinder_face(6., normal=(0., 1., 1.)), 'parallel cylinder axes'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_cylinder_rails(first, other)


def fixture():
    first = group_fixture.round_support('cylinder', [5., 10.])
    second = group_fixture.round_support('cylinder', [5., 10.], ('offset', 0., 0.))
    plane = Feature.create('Receiving sketch plane', 'datum_plane', {})
    sketch = Feature.create('Section', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([first, second, plane, sketch], {'offset': '6 mm'})
    return graph, first, second, sketch


def selection(graph, feature):
    shape = graph.results[feature.id]
    index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return feature.id, shape, graph.body_names[feature.id], index


class LinkedCylinderRailTest(unittest.TestCase):
    def test_native_rail_names_follow_parametric_radius_crossing_and_archive(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second), exact_cylinder=True)
        self.assertEqual(link['direction_mode'], CYLINDER_RAIL_SECTION)
        self.assertEqual(link['section_roles'], ['negative:1', 'positive:1'])
        self.assertFalse(link['source_face']['track_survivors'])
        expected_names = [f"{link['id']}:section:{i}:1" for i in (1, 2)]
        self.assertEqual([name for name, _ in geometry.edges], expected_names)
        with self.assertRaisesRegex(ValueError, 'ordered straight rail identities'):
            validate_surface_projection({**link, 'section_roles': list(reversed(link['section_roles']))})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'offset': '8 mm'})
        changed = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in changed], expected_names)
        for (_, line), sign in zip(changed, (-1, 1), strict=True):
            point = line.position_at(.5)
            np.testing.assert_allclose((point.X, point.Y), (4., sign * 3.), atol=1e-8)
        graph.set_parameters({'offset': '12 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        cached = graph.results[sketch.id].linked_edges
        group_fixture.assert_same_named_geometry(cached, changed)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Exact cylinder rails.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as old:
                entries = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_RAIL_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': 96})
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_native_two_face_panel_can_review_straight_branches_and_apply_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, manager)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        checkbox = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderRails')
        self.assertIsNotNone(checkbox)
        checkbox.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second)[3]
        manager._on_click()
        manager._on_click()
        self.assertEqual(len(session.review_rows), 2)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Negative-side rail 1', 'Positive-side rail 1'])
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CYLINDER_RAIL_SECTION)
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 2)
        self.assertFalse(statuses)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
