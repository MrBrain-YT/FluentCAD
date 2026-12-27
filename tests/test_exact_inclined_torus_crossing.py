"""A certified central inclined section keeps its two complete native branches."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_inclined_torus_section import (
    INCLINED_TORUS_ARCHIVE, INCLINED_TORUS_CROSSING, INCLINED_TORUS_CROSSING_ARCHIVE,
    exact_inclined_torus_crossing, exact_inclined_torus_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_exact_inclined_torus_section as reference
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


ROLES = ['villarceau-negative:1', 'villarceau-positive:1']


def layout():
    base = _frozen(cad.Solid.make_torus(8., 2.))
    plate = reference.plate(0., 22., 22.)
    frozen = _frozen(cad.Solid.extrude(plate, -reference.N*.2))
    moved = Feature.create('Shift the crossing plane', 'move', {'translation': [0., 0., 'shift']}, frozen.id)
    same_plane = Feature.create('Inclined datum', 'datum_plane', {
        'origin': [0., 0., 0.], 'normal': list(reference.N), 'x_dir': list(reference.U),
    })
    base_plane = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 1.]})
    receiver = Feature.create('Crossing circles', 'planar_sketch', {
        'points': {'p': [15., 0.]}, 'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.}],
    }, base_plane.id)
    graph = FeatureGraph([base, frozen, moved, same_plane, base_plane, receiver], {'shift': '0 mm'})
    return graph, base, moved, same_plane, receiver


def linked(graph, first, second):
    return make_face_pair_intersection(*reference.selection(graph, first), *reference.selection(graph, second, planar=True),
                                       exact_inclined_torus_crossing=True)


class InclinedTorusCrossingTest(TestCase):
    def test_exact_native_circle_pair_through_both_transverse_contacts_in_two_poses(self):
        for pose in (cad.Location(), cad.Pos(11., -2., 7.) * cad.Rot(28., -17., 13.)):
            with self.subTest(pose=pose):
                torus = reference.wall(cad.Solid.make_torus(8., 2.)).moved(pose)
                plate = reference.plate(0., 22., 22.).moved(pose)
                full = exact_inclined_torus_crossing(torus, plate)
                self.assertEqual([row.role for row in full], ROLES)
                circles = [row.edge for row in full]
                for edge, sign in zip(circles, (-1, 1), strict=True):
                    self.assertTrue(edge.is_closed)
                    self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                    self.assertAlmostEqual(edge.length, math.tau * 8., places=9)
                    for t in (0., .11, .38, .62, .86):
                        point = edge.position_at(t)
                        vertex = cad.Vertex(*point)
                        self.assertLess(vertex.distance_to(torus), 2.e-6)
                        self.assertLess(vertex.distance_to(plate), 2.e-6)
                        p = vertex.moved(pose.inverse()).center()
                        self.assertAlmostEqual((p - sign*2.*reference.V).length, 8., places=9)
                        self.assertAlmostEqual((math.hypot(p.X, p.Y)-8.)**2 + p.Z**2, 4., places=9)
                for sign in (-1, 1):
                    contact = sign * math.sqrt(60.) * reference.U
                    point = cad.Vertex(*contact).moved(pose)
                    self.assertTrue(all(point.distance_to(edge) < 1.e-7 for edge in circles))
                    tangents = [(contact - side*2.*reference.V).cross(reference.N).normalized()
                                for side in (-1, 1)]
                    self.assertAlmostEqual(abs(tangents[0].dot(tangents[1])), .875, places=10)
                reverse = exact_inclined_torus_crossing(reference.plate(0., 22., 22., normal=-reference.N).moved(pose),
                                                         torus)
                group_fixture.assert_same_named_geometry(tuple((row.role, row.edge) for row in full),
                                                         tuple((row.role, row.edge) for row in reverse))

    def test_bounded_crossing_strictly_refuses_partial_and_nonexact_supports(self):
        torus = reference.wall(cad.Solid.make_torus(8., 2.))
        with self.assertRaisesRegex(ValueError, 'shared tangencies'):
            exact_inclined_torus_sections(torus, reference.plate(0., 22., 22.))
        near = math.asin(.25) + .00001
        tilt = cad.Vector(math.cos(near), 0., math.sin(near))
        for plate, reason in (
            (reference.plate(), 'complete'),
            (reference.plate(0., 14., 22.), 'complete'),
            (reference.plate(0., 22., 22., offset=.001), 'pass through the torus center'),
            (reference.plate(0., 22., 22., x=tilt, normal=tilt.cross(reference.V)), 'plane angle'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                exact_inclined_torus_crossing(torus, plate)
        sector = reference.wall(cad.Solid.make_torus(8., 2., major_angle=300.))
        with self.assertRaisesRegex(ValueError, 'complete'):
            exact_inclined_torus_crossing(sector, reference.plate(0., 22., 22.))

    def test_exact_relink_roles_archive_recover_and_same_plane_stays_reference_only(self):
        graph, first, second, same_plane, receiver = layout()
        recipe, original = linked(graph, first, second)
        names = {name for name, _ in original.edges}
        self.assertEqual(GroupSurfaceRepairPlan(recipe).settings, (INCLINED_TORUS_CROSSING, None))
        self.assertEqual(recipe['section_roles'], ROLES)
        with self.assertRaisesRegex(ValueError, 'ordered complete native circles'):
            validate_surface_projection({**recipe, 'section_roles': ROLES[::-1]})
        with self.assertRaisesRegex(ValueError, 'ordered complete native circles'):
            validate_surface_projection({**recipe, 'section_topology': [
                {'closed': False, 'types': ['CIRCLE']}, {'closed': True, 'types': ['CIRCLE']}]})
        graph.edit(receiver.id, parameters={**receiver.parameters, 'links': [recipe]})
        reference_only = redefine_sketch_plane(graph, receiver.id, same_plane.id, allow_reorient=True).graph
        result = reference_only.results[receiver.id]
        self.assertEqual(result.reference_section_curves, names)
        self.assertEqual(len(result.profiles), 1)
        self.assertAlmostEqual(result.profiles[0].area, math.pi)
        group_fixture.assert_same_named_geometry(original.edges, result.linked_edges)
        reference_only.set_parameters({'shift': '.2 mm'})
        self.assertEqual(lost_projections(reference_only, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(reference_only.results[receiver.id].unresolved_section_curves, names)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Complete inclined toroidal section.fcad')
            save_snapshot(snapshot, reference_only.latest_solid, [], [], feature_graph=reference_only)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), reference_only.to_data())
            with ZipFile(snapshot) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], INCLINED_TORUS_CROSSING_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': INCLINED_TORUS_ARCHIVE})
            with ZipFile(snapshot, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, receiver.id))
        group_fixture.assert_same_named_geometry(original.edges, opened.results[receiver.id].linked_edges)

    def test_native_russian_review_keeps_each_closed_actor_and_applies_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, _, receiver = layout()
        editor, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        before = graph.to_data()
        owner.choose_sketch_link_source = lambda kind, title, *, allowed=None: (
            second.id if title == owner.shell_language.text('Choose the Second Solid') else first.id)

        def preview():
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
            panel = owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorusCrossing')
            old = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorus')
            self.assertIsNotNone(exact)
            self.assertIn('пересекающиеся окружности', exact.text())
            exact.setChecked(True)
            self.assertFalse(old.isEnabled())
            session = editor.sketch_modifier
            session._picked_source = lambda: reference.selection(graph, first)[3]
            session._picked_target = lambda: reference.selection(graph, second, planar=True)[3]
            editor._on_click()
            editor._on_click()
            self.assertTrue(panel.apply_button.isEnabled(), (statuses, session.preview_link))
            self.assertEqual(session.preview_link['direction_mode'], INCLINED_TORUS_CROSSING)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 2)
            self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                             ['Первая полная наклонная окружность', 'Вторая полная наклонная окружность'])
            self.assertEqual(len(session.section_actors), 2)
            review.rows.setCurrentItem(review.rows.topLevelItem(1))
            self.assertEqual(session.highlighted_section, '1:2')
            self.assertEqual(editor.history_edit_graph.to_data(), before)
            return panel

        preview().done_button.click()
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        panel = preview()
        panel.apply_button.click()
        panel.done_button.click()
        result = editor.history_edit_graph.results[receiver.id]
        self.assertEqual(len(result.reference_section_curves), 2)
        self.assertEqual(len(result.profiles), 1)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
