"""Finite two-contact Villarceau pairs keep exact native arc topology."""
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
    INCLINED_TORUS_ONE_CONTACT_ARCHIVE, INCLINED_TORUS_TWO_OPEN_CONTACTS,
    INCLINED_TORUS_TWO_OPEN_CONTACTS_ARCHIVE, exact_inclined_torus_crossing, exact_inclined_torus_one_contact,
    exact_inclined_torus_two_open_contacts,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_exact_inclined_torus_section as fixture
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


U, V, N = fixture.U, fixture.V, fixture.N
ROLES = ['villarceau-negative-contact-both:1', 'villarceau-positive-contact-both:1']


def layout():
    body = _frozen(cad.Solid.make_torus(8., 2.))
    plate = _frozen(cad.Solid.extrude(fixture.plate(0., 22., 14.), -.2*N))
    moved = Feature.create('Slide the finite incline', 'move', {
        'translation': [f'u * {U.X:.16g}', 'v', f'u * {U.Z:.16g}'],
    }, plate.id)
    same_plane = Feature.create('Inclined datum', 'datum_plane', {
        'origin': [0., 0., 0.], 'normal': list(N), 'x_dir': list(U),
    })
    base_plane = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 1.]})
    receiver = Feature.create('Finite crossing', 'planar_sketch', {
        'points': {'p': [15., 0.]}, 'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.}],
    }, base_plane.id)
    graph = FeatureGraph([body, plate, moved, same_plane, base_plane, receiver], {'u': '0 mm', 'v': '0 mm'})
    return graph, body, moved, same_plane, receiver


def linked(graph, first, second):
    return make_face_pair_intersection(*fixture.selection(graph, first), *fixture.selection(graph, second, planar=True),
                                       exact_inclined_torus_two_open_contacts=True)


class InclinedTorusTwoOpenContactsTest(TestCase):
    def test_exact_finite_lengths_branch_centers_and_two_interior_contacts_in_rigid_poses(self):
        for pose in (cad.Location(), cad.Pos(11., -2., 7.) * cad.Rot(28., -17., 13.)):
            with self.subTest(pose=pose):
                torus = fixture.wall(cad.Solid.make_torus(8., 2.)).moved(pose)
                plate = fixture.plate(0., 22., 14.).moved(pose)
                pair = exact_inclined_torus_two_open_contacts(torus, plate)
                self.assertEqual([row.role for row in pair], ROLES)
                contacts = [cad.Vertex(*(side*math.sqrt(60.)*U)).moved(pose) for side in (-1, 1)]
                for row, sign in zip(pair, (-1, 1), strict=True):
                    edge = row.edge
                    self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                    self.assertFalse(edge.is_closed)
                    self.assertAlmostEqual(edge.length, 8.*(math.tau - 2.*math.acos(5./8.)), places=7)
                    for x in (0., .12, .43, .71, 1.):
                        vertex = cad.Vertex(*edge.position_at(x))
                        self.assertLess(vertex.distance_to(torus), 2.e-6)
                        self.assertLess(vertex.distance_to(plate), 2.e-6)
                        position = vertex.moved(pose.inverse()).center()
                        self.assertAlmostEqual((position - sign*2.*V).length, 8., places=8)
                    for crossing in contacts:
                        self.assertLess(crossing.distance_to(edge), 1.e-7)
                        self.assertTrue(all(crossing.distance_to(end) > 1. for end in edge.vertices()))
                reverse = cad.Face.make_rect(22., 14., cad.Plane((0., 0., 0.), x_dir=U, z_dir=-N)).moved(pose)
                flipped = exact_inclined_torus_two_open_contacts(reverse, torus)
                group_fixture.assert_same_named_geometry(tuple((row.role, row.edge) for row in pair),
                                                         tuple((row.role, row.edge) for row in flipped))

    def test_refuses_wrong_contact_topology_and_preserves_earlier_modes(self):
        torus = fixture.wall(cad.Solid.make_torus(8., 2.))
        for plate, reason in (
                (fixture.plate(0., 22., 22.), 'one open arc'),
                (fixture.plate(0., 22., 14., offset=.001), 'pass through the torus center'),
                (cad.Face.make_rect(6., 22., cad.Plane(6.*U, x_dir=U, z_dir=N)), 'both shared crossings'),
                (cad.Face.make_rect(2.*math.sqrt(60.), 14., cad.Plane((0., 0., 0.), x_dir=U, z_dir=N)), 'open arc|inside both')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                exact_inclined_torus_two_open_contacts(torus, plate)
        finite = fixture.plate(0., 22., 14.)
        with self.assertRaisesRegex(ValueError, 'must be complete'):
            exact_inclined_torus_crossing(torus, finite)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            exact_inclined_torus_one_contact(torus, finite)

    def test_archive_version_lost_group_and_coplanar_redefine_keep_ordered_branches(self):
        graph, body, slab, same_plane, receiver = layout()
        recipe, original = linked(graph, body, slab)
        self.assertEqual(recipe['section_roles'], ROLES)
        self.assertEqual(GroupSurfaceRepairPlan(recipe).settings, (INCLINED_TORUS_TWO_OPEN_CONTACTS, None))
        ids = tuple(name for name, _ in original.edges)
        with self.assertRaisesRegex(ValueError, 'ordered branches'):
            validate_surface_projection({**recipe, 'section_roles': ROLES[::-1]})
        graph.edit(receiver.id, parameters={**receiver.parameters, 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, same_plane.id, allow_reorient=True).graph
        result = graph.results[receiver.id]
        group_fixture.assert_same_named_geometry(original.edges, result.linked_edges)
        self.assertEqual(result.reference_section_curves, set(ids))
        self.assertAlmostEqual(result.profiles[0].area, math.pi)
        graph.set_parameters({'u': '0 mm', 'v': '.2 mm'})
        live = graph.results[receiver.id].linked_edges
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertEqual(tuple(name for name, _ in live), ids)
        self.assertGreater(abs(live[0][1].length - original.edges[0][1].length), .1)
        graph.set_parameters({'u': '6 mm', 'v': '0 mm'})
        self.assertEqual([row.identifier for row in lost_projections(graph, receiver.id)], [recipe['id']])
        self.assertEqual(graph.results[receiver.id].unresolved_section_curves, set(ids))
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Finite double crossing.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(snapshot) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], INCLINED_TORUS_TWO_OPEN_CONTACTS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': INCLINED_TORUS_ONE_CONTACT_ARCHIVE})
            with ZipFile(snapshot, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        opened.set_parameters({'u': '0 mm', 'v': '0 mm'})
        self.assertFalse(lost_projections(opened, receiver.id))
        group_fixture.assert_same_named_geometry(original.edges, opened.results[receiver.id].linked_edges)

    def test_native_russian_review_draws_both_finite_branches_then_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, slab, _, receiver = layout()
        editor, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.choose_sketch_link_source = lambda kind, title, *, allowed=None: (
            slab.id if title == owner.shell_language.text('Choose the Second Solid') else body.id)
        before = graph.to_data()

        def preview():
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
            panel = owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorusTwoOpenContacts')
            prior = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorusOneContact')
            self.assertIn('с двумя пересечениями', exact.text())
            exact.setChecked(True)
            self.assertFalse(prior.isEnabled())
            session = editor.sketch_modifier
            session._picked_source = lambda: fixture.selection(graph, body)[3]
            session._picked_target = lambda: fixture.selection(graph, slab, planar=True)[3]
            editor._on_click()
            editor._on_click()
            self.assertTrue(panel.apply_button.isEnabled(), (statuses, session.preview_link))
            self.assertEqual(session.preview_link['direction_mode'], INCLINED_TORUS_TWO_OPEN_CONTACTS)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                             [f'Наклонная дуга {i}, два внутренних пересечения' for i in (1, 2)])
            self.assertEqual(len(session.section_actors), 2)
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
