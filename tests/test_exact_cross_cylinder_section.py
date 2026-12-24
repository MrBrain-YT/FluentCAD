"""Verify exact elliptical branches of finite perpendicular cylinders."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_cross_cylinder_section import (
    CROSS_CYLINDER_ARCHIVE, CROSS_CYLINDER_SECTION, exact_cross_cylinder_sections, valid_cross_cylinder_roles,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_cylinder_rail_section import cylinder_face, selection
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def across(x=-4., height=8., radius=5., *, y=0.):
    wall = cad.Solid.make_cylinder(radius, height, cad.Plane((x, y, 0.), z_dir=(1., 0., 0.), x_dir=(0., 1., 0.)))
    face, = [item for item in wall.faces() if item.geom_type == cad.GeomType.CYLINDER]
    return face


class ExactCrossCylinderArcTest(unittest.TestCase):
    def test_four_disjoint_native_arcs_follow_the_two_analytic_ellipses(self):
        rising = cylinder_face(0., 1., 3.)
        crossing = across()
        arcs = exact_cross_cylinder_sections(rising, crossing)
        roles = [arc.role for arc in arcs]
        self.assertEqual(roles, ['difference:1', 'difference:2', 'sum:1', 'sum:2'])
        self.assertTrue(valid_cross_cylinder_roles(roles))
        for arc in arcs:
            edge = arc.edge
            self.assertFalse(edge.is_closed)
            self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
            data = BRepAdaptor_Curve(edge.wrapped).Ellipse()
            self.assertAlmostEqual(data.MajorRadius(), math.sqrt(2.)*5.)
            self.assertAlmostEqual(data.MinorRadius(), 5.)
            zz = sorted(edge.position_at(t).Z for t in (0., 1.))
            self.assertAlmostEqual(zz[0], 1.)
            self.assertAlmostEqual(zz[1], 4.)
            for t in (0., .3, .7, 1.):
                p = edge.position_at(t)
                self.assertAlmostEqual(p.Y**2+p.X**2, 25.)
                self.assertAlmostEqual(p.Y**2+p.Z**2, 25.)
                self.assertAlmostEqual(p.X, p.Z if arc.branch == 'difference' else -p.Z)

    def test_second_cylinder_trim_can_keep_only_one_ellipse_family(self):
        first = cylinder_face(0., 1., 4.)
        arcs = exact_cross_cylinder_sections(first, across(x=2., height=1.))
        self.assertEqual([arc.role for arc in arcs], ['difference:1', 'difference:2'])
        for arc in arcs:
            ends = sorted(arc.edge.position_at(t).X for t in (0., 1.))
            self.assertAlmostEqual(ends[0], 2.)
            self.assertAlmostEqual(ends[1], 3.)
            self.assertAlmostEqual(arc.edge.position_at(.5).X, arc.edge.position_at(.5).Z)

    def test_singular_full_branches_and_ineligible_supports_fail_closed(self):
        first = cylinder_face(0., -5., 10.)
        with self.assertRaisesRegex(ValueError, 'shared cylinder tangency'):
            exact_cross_cylinder_sections(first, across(x=-5., height=10.))
        bounded = cylinder_face(0., 1., 3.)
        for second, message in (
                (across(radius=4.), 'equal cylinder radii'),
                (across(y=.1), 'axes do not intersect'),
                (cylinder_face(6.), 'meet at a right angle'),
                (across(x=7., height=2.), 'no supported elliptical crossing arcs'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_cross_cylinder_sections(bounded, second)


def fixture():
    vertical = cad.Solid.make_cylinder(5., 3., cad.Plane((0., 0., 1.)))
    horizontal = cad.Solid.make_cylinder(5., 8., cad.Plane((-4., 0., 0.), z_dir=(1., 0., 0.), x_dir=(0., 1., 0.)))
    first, source = _frozen(vertical), _frozen(horizontal)
    second = Feature.create('Slide the second cylinder', 'move', {'translation': ['shift', 0., 0.]}, source.id)
    plane = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Elliptical crossings', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, source, second, plane, sketch], {'shift': '0 mm'}), first, second, sketch


class LinkedCrossCylinderSectionsTest(unittest.TestCase):
    def test_exact_ellipses_retain_roles_then_use_last_valid_spatial_cache(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(
            *selection(graph, first), *selection(graph, second), exact_cross=True)
        self.assertEqual(link['direction_mode'], CROSS_CYLINDER_SECTION)
        self.assertEqual(link['section_roles'], ['difference:1', 'difference:2', 'sum:1', 'sum:2'])
        self.assertTrue(all(edge.geom_type == cad.GeomType.ELLIPSE for _, edge in geometry.edges))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.5 mm'})
        valid = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in valid], [name for name, _ in geometry.edges])
        self.assertGreater(sum(edge.length for _, edge in geometry.edges), sum(edge.length for _, edge in valid))
        graph.set_parameters({'shift': '6 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(valid, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Exact perpendicular section.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], CROSS_CYLINDER_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': 96})
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_real_panel_switches_exact_cylinder_mode_then_commits_four_elliptical_arcs(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCrossCylinder')
        parallel = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderRails')
        self.assertIsNotNone(exact)
        parallel.setChecked(True)
        self.assertFalse(exact.isEnabled())
        parallel.setChecked(False)
        self.assertTrue(exact.isEnabled())
        exact.setChecked(True)
        self.assertFalse(parallel.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CROSS_CYLINDER_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 4)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'First elliptical branch, arc 1')
        self.assertEqual(review.rows.topLevelItem(2).text(0), 'Second elliptical branch, arc 1')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 4)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
