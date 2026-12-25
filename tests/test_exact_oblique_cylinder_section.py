"""Finite equal-radius oblique crossings retain their analytic ellipse branches."""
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
    OBLIQUE_CROSS_CYLINDER_ARCHIVE, OBLIQUE_CROSS_CYLINDER_SECTION, exact_cross_cylinder_sections,
    exact_oblique_cross_cylinder_sections, valid_cross_cylinder_roles,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_cylinder_rail_section import selection
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def body(axis, start, depth, *, origin=cad.Vector(0, 0, 0), radius=5., angle=360.):
    return cad.Solid.make_cylinder(radius, depth, cad.Plane(origin + axis * start,
                                  x_dir=(0., 1., 0.), z_dir=axis), angle)


def wall(solid):
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)


def slanted(degrees):
    angle = math.radians(degrees)
    return cad.Vector(math.sin(angle), 0., math.cos(angle))


def fixture():
    vertical, other = cad.Vector(0., 0., 1.), slanted(60.)
    first = _frozen(body(vertical, .9, 1.3))
    source = _frozen(body(other, -10., 20.))
    shifted = Feature.create('Shift the crossing cylinder', 'move', {'translation': [0., 'shift', 0.]}, source.id)
    plane = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Oblique section curves', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, source, shifted, plane, sketch], {'shift': '0 mm'}), first, shifted, sketch


class ExactObliqueCylinderSectionTest(unittest.TestCase):
    def test_both_ellipses_are_native_and_match_both_supports_at_every_checked_station(self):
        origin = cad.Vector(6., -3., 11.)
        axis = cad.Vector(0., 0., 1.)
        for degrees in (40., 65., 112.):
            with self.subTest(degrees=degrees):
                second_axis = slanted(degrees)
                supports = (wall(body(axis, .3, .7, origin=origin)),
                            wall(body(second_axis, -20., 40., origin=origin)))
                arcs = exact_oblique_cross_cylinder_sections(*supports)
                self.assertEqual([arc.role for arc in arcs], ['difference:1', 'difference:2', 'sum:1', 'sum:2'])
                angle = math.radians(degrees) / 2.
                expected = {'difference': 5. / math.sin(angle), 'sum': 5. / math.cos(angle)}
                for arc in arcs:
                    self.assertFalse(arc.edge.is_closed)
                    self.assertEqual(arc.edge.geom_type, cad.GeomType.ELLIPSE)
                    ellipse = BRepAdaptor_Curve(arc.edge.wrapped).Ellipse()
                    self.assertAlmostEqual(ellipse.MajorRadius(), expected[arc.branch], places=7)
                    self.assertAlmostEqual(ellipse.MinorRadius(), 5., places=7)
                    self.assertLess((cad.Vector(ellipse.Location().Coord()) - origin).length, 1.e-7)
                    stations = sorted((arc.edge.position_at(t) - origin).dot(axis) for t in (0., 1.))
                    self.assertAlmostEqual(stations[0], .3, places=6)
                    self.assertAlmostEqual(stations[1], 1., places=6)
                    for fraction in (0., .17, .4, .87, 1.):
                        point = arc.edge.position_at(fraction)
                        radial = point - origin
                        for face, direction in zip(supports, (axis, second_axis), strict=True):
                            self.assertAlmostEqual(radial.cross(direction).length, 5., places=7)
                            self.assertLess(cad.Vertex(*point).distance_to(face), 2.e-6)
                with self.assertRaisesRegex(ValueError, 'right angle'):
                    exact_cross_cylinder_sections(*supports)

    def test_short_second_cylinder_removes_the_entire_opposite_bisector_branch(self):
        axis, other = cad.Vector(0., 0., 1.), slanted(60.)
        first = wall(body(axis, .3, 2.4))
        second = wall(body(other, 1.1, .7))
        arcs = exact_oblique_cross_cylinder_sections(first, second)
        self.assertEqual([arc.role for arc in arcs], ['difference:1', 'difference:2'])
        for arc in arcs:
            ends = sorted(arc.edge.position_at(t).dot(other) for t in (0., 1.))
            self.assertAlmostEqual(ends[0], 1.1, places=7)
            self.assertAlmostEqual(ends[1], 1.8, places=7)
            self.assertAlmostEqual(arc.edge.position_at(.5).dot(axis), arc.edge.position_at(.5).dot(other), places=7)

    def test_ineligible_supports_and_shared_tangencies_fail_closed(self):
        axis, other = cad.Vector(0., 0., 1.), slanted(60.)
        first = wall(body(axis, 1., 2.))
        for second, message in (
            (body(other, -10., 20., radius=4.), 'equal cylinder radii'),
            (body(other, -10., 20., origin=cad.Vector(0., .01, 0.)), 'axes do not intersect'),
            (body(slanted(10.), -10., 20.), 'at least 15°'),
            (body(other, 25., 10.), 'no supported elliptical crossing arcs'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_oblique_cross_cylinder_sections(first, wall(second))
        with self.assertRaisesRegex(ValueError, 'shared cylinder tangency'):
            exact_oblique_cross_cylinder_sections(wall(body(axis, -10., 20.)), wall(body(other, -20., 40.)))

    def test_same_roles_survive_archive_614_and_skew_uses_last_valid_geometry(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second),
                                                     exact_oblique_cross=True)
        self.assertEqual(link['direction_mode'], OBLIQUE_CROSS_CYLINDER_SECTION)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (OBLIQUE_CROSS_CYLINDER_SECTION, None))
        self.assertTrue(valid_cross_cylinder_roles(link['section_roles']))
        self.assertTrue(all(edge.geom_type == cad.GeomType.ELLIPSE for _, edge in geometry.edges))
        with self.assertRaisesRegex(ValueError, 'ordered native elliptical arcs'):
            validate_surface_projection({**link, 'section_roles': list(reversed(link['section_roles']))})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.1 mm'})
        lost, = lost_projections(graph, sketch.id)
        self.assertEqual(lost.identifier, link['id'])
        group_fixture.assert_same_named_geometry(geometry.edges, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Oblique elliptical branches.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], OBLIQUE_CROSS_CYLINDER_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 590})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_native_panel_previews_exact_ellipses_and_applies_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        oblique = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactObliqueCylinder')
        old = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCrossCylinder')
        self.assertIsNotNone(oblique)
        old.setChecked(True)
        self.assertFalse(oblique.isEnabled())
        old.setChecked(False)
        oblique.setChecked(True)
        self.assertFalse(old.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], OBLIQUE_CROSS_CYLINDER_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 4)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'First elliptical branch, arc 1')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 4)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)

    def test_native_relink_replaces_skewed_support_without_renaming_ellipses(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        alternate = _frozen(body(slanted(60.), -9., 18.))
        graph = graph.inserting(len(graph.features) - 1, [alternate])
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second),
                                                     exact_oblique_cross=True)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.2 mm'})
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, alternate, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        session = editor.sketch_modifier
        panel = owner.sketch_modifier_panel
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, alternate)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], OBLIQUE_CROSS_CYLINDER_SECTION)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        repaired = editor.history_edit_graph
        self.assertFalse(lost_projections(repaired, sketch.id))
        saved, = repaired.feature_step(sketch.id).parameters['links']
        self.assertEqual((saved['id'], saved['section_roles']), (link['id'], link['section_roles']))
        group_fixture.assert_same_named_geometry(geometry.edges, repaired.results[sketch.id].linked_edges)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
