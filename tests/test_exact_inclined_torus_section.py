"""Finite Villarceau arcs remain native circles through save and replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_inclined_torus_section import (
    INCLINED_TORUS_ARCHIVE, INCLINED_TORUS_SECTION, exact_inclined_torus_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


U = cad.Vector(math.sqrt(60.) / 8., 0., .25)
V = cad.Vector(0., 1., 0.)
N = U.cross(V)


def plate(y=4., width=16., length=6., *, offset=0., x=U, normal=N):
    return cad.Face.make_rect(width, length, cad.Plane(V*y + normal*offset, x_dir=x, z_dir=normal))


def wall(shape):
    return next(face for face in shape.faces() if face.geom_type == cad.GeomType.TORUS)


def fixture():
    ring = _frozen(cad.Solid.make_torus(8., 2.))
    sheet = _frozen(cad.Solid.extrude(plate(), -N*.2))
    shifted = Feature.create('Shift the inclined slice', 'move', {'translation': [0., 0., 'shift']}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Inclined torus arcs', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([ring, sheet, shifted, support, sketch], {'shift': '0 mm'}), ring, shifted, sketch


def selection(graph, step, *, planar=False):
    result = graph.results[step.id]
    faces = result.faces()
    index = min(range(len(faces)), key=lambda i: abs(N.dot(faces[i].center()))) if planar else next(
        i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.TORUS)
    return step.id, result, graph.body_names[step.id], index


class ExactInclinedTorusSectionTest(unittest.TestCase):
    def assert_certified_arcs(self, arcs, support, finite_plate, *, inverse=None):
        for part in arcs:
            edge = part.edge
            self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.radius, 8., places=7)
            for t in (0., .13, .33, .71, 1.):
                point = edge.position_at(t)
                self.assertLess(cad.Vertex(*point).distance_to(support), 2.e-6)
                self.assertLess(cad.Vertex(*point).distance_to(finite_plate), 2.e-6)
                point = point if inverse is None else inverse(point)
                self.assertAlmostEqual(N.dot(point), 0., places=7)
                self.assertAlmostEqual((math.hypot(point.X, point.Y)-8.)**2 + point.Z**2, 4., places=7)
                center = V * (-2. if part.role.startswith('villarceau-negative') else 2.)
                self.assertAlmostEqual((point-center).length, 8., places=7)

    def test_exact_native_arcs_share_one_inclined_plane_but_keep_their_two_circle_radii(self):
        support, finite_plate = wall(cad.Solid.make_torus(8., 2.)), plate()
        arcs = exact_inclined_torus_sections(finite_plate, support)
        self.assertEqual([row.role for row in arcs],
                         ['villarceau-negative:1', 'villarceau-positive:1', 'villarceau-positive:2'])
        self.assert_certified_arcs(arcs, support, finite_plate)
        flipped = exact_inclined_torus_sections(support, plate(normal=-N))
        group_fixture.assert_same_named_geometry(tuple((part.role, part.edge) for part in arcs),
                                                 tuple((part.role, part.edge) for part in flipped))

    def test_toroidal_sector_and_planar_window_both_clip_the_actual_circle(self):
        angle = math.radians(65.)
        ring_plane = cad.Plane((0., 0., 0.), x_dir=(math.cos(angle), math.sin(angle), 0.))
        major_sector = wall(cad.Solid.make_torus(8., 2., ring_plane, major_angle=50.))
        arcs = exact_inclined_torus_sections(major_sector, plate())
        self.assertEqual([row.role for row in arcs], ['villarceau-negative:1'])
        self.assert_certified_arcs(arcs, major_sector, plate())
        endpoints = sorted(math.degrees(math.atan2(part.center().Y, part.center().X)) for part in arcs[0].edge.vertices())
        self.assertAlmostEqual(endpoints[0], 65., places=6)
        self.assertAlmostEqual(endpoints[1], 115., places=6)
        small_plate = plate(5., 7., 5.)
        small, = exact_inclined_torus_sections(wall(cad.Solid.make_torus(8., 2.)), small_plate)
        self.assertLess(small.edge.length, 8.)

    def test_rotated_and_translated_supports_keep_the_same_finite_branch_geometry(self):
        support, finite_plate = wall(cad.Solid.make_torus(8., 2.)), plate()
        pose = cad.Location((11., -2., 7.), (28., -17., 13.))
        moved_support, moved_plate = support.moved(pose), finite_plate.moved(pose)
        moved = exact_inclined_torus_sections(moved_support, moved_plate)
        original = exact_inclined_torus_sections(support, finite_plate)
        group_fixture.assert_same_named_geometry(
            tuple((arc.role, arc.edge.moved(pose)) for arc in original),
            tuple((arc.role, arc.edge) for arc in moved))
        self.assert_certified_arcs(moved, moved_support, moved_plate,
                                   inverse=lambda point: cad.Vertex(*point).moved(pose.inverse()).center())

    def test_center_angle_and_both_contact_points_are_checked(self):
        support = wall(cad.Solid.make_torus(8., 2.))
        for boundary, reason in (
            (plate(offset=.001), 'pass through the torus center'),
            (plate(x=cad.Vector(1., 0., 0.), normal=cad.Vector(0., 0., 1.)), 'plane angle'),
            (plate(y=0., width=22., length=22.), 'shared tangencies'),
            (plate(y=15., width=12., length=2.), 'no supported inclined torus arcs'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                exact_inclined_torus_sections(boundary, support)

    def test_archived_native_circle_roles_survive_lost_cache_and_replay(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                                     exact_inclined_torus=True)
        self.assertEqual(link['direction_mode'], INCLINED_TORUS_SECTION)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (INCLINED_TORUS_SECTION, None))
        with self.assertRaisesRegex(ValueError, 'ordered native circular arcs'):
            validate_surface_projection({**link, 'section_roles': list(reversed(link['section_roles']))})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.2 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(geometry.edges, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Inclined torus arcs.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], INCLINED_TORUS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 615})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_real_panel_reviews_transverse_arcs_and_commits_as_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorus')
        self.assertIsNotNone(exact)
        exact.setChecked(True)
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], INCLINED_TORUS_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 3)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'First inclined circle, arc 1')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 3)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
