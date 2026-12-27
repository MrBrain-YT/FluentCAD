"""Finite inclined torus branches pin their one shared interior contact."""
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
    INCLINED_TORUS_CROSSING_ARCHIVE, INCLINED_TORUS_ONE_CONTACT, INCLINED_TORUS_ONE_CONTACT_ARCHIVE,
    exact_inclined_torus_crossing, exact_inclined_torus_one_contact, exact_inclined_torus_sections,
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


U, V, N = reference.U, reference.V, reference.N


def rectangle(start, stop, *, offset=0., center_v=0., height=22.):
    origin = (start + stop) * .5 * U + center_v * V + offset * N
    return cad.Face.make_rect(stop - start, height, cad.Plane(origin, x_dir=U, z_dir=N))


def roles(contact):
    return [f'villarceau-{branch}-contact-{contact}:1' for branch in ('negative', 'positive')]


def layout():
    base = _frozen(cad.Solid.make_torus(8., 2.))
    plate = _frozen(cad.Solid.extrude(rectangle(3., 9.), -.2*N))
    moved = Feature.create('Slide the finite incline in its plane', 'move', {
        'translation': [f'shift * {U.X:.16g}', 0., f'shift * {U.Z:.16g}'],
    }, plate.id)
    same_plane = Feature.create('Inclined receiving datum', 'datum_plane', {
        'origin': [0., 0., 0.], 'normal': list(N), 'x_dir': list(U),
    })
    base_plane = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 1.]})
    receiver = Feature.create('One crossing', 'planar_sketch', {
        'points': {'p': [15., 0.]}, 'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.}],
    }, base_plane.id)
    return FeatureGraph([base, plate, moved, same_plane, base_plane, receiver], {'shift': '0 mm'}), (
        base, moved, same_plane, receiver)


def section(graph, first, second):
    return make_face_pair_intersection(*reference.selection(graph, first), *reference.selection(graph, second, planar=True),
                                       exact_inclined_torus_one_contact=True)


class InclinedTorusOneContactTest(TestCase):
    def test_exact_native_open_branches_in_both_poses_pin_either_contact_and_keep_endpoints(self):
        for sign in (-1, 1):
            start, end = (-9., -3.) if sign < 0 else (3., 9.)
            for pose in (cad.Location(), cad.Pos(11., -2., 7.) * cad.Rot(28., -17., 13.)):
                with self.subTest(sign=sign, pose=pose):
                    torus = reference.wall(cad.Solid.make_torus(8., 2.)).moved(pose)
                    plate = rectangle(start, end).moved(pose)
                    pair = exact_inclined_torus_one_contact(torus, plate)
                    self.assertEqual([row.role for row in pair], roles('plus' if sign > 0 else 'minus'))
                    shared = cad.Vertex(*(sign*math.sqrt(60.)*U)).moved(pose)
                    other = cad.Vertex(*(-sign*math.sqrt(60.)*U)).moved(pose)
                    local = lambda point: cad.Vertex(*point).moved(pose.inverse()).center()
                    for row, branch in zip(pair, (-1, 1), strict=True):
                        edge = row.edge
                        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                        self.assertFalse(edge.is_closed)
                        self.assertAlmostEqual(edge.length, 16.*math.acos(3./8.), places=7)
                        self.assertLess(shared.distance_to(edge), 1.e-7)
                        self.assertGreater(other.distance_to(edge), 1.)
                        endpoints = edge.vertices()
                        self.assertTrue(all(shared.distance_to(p) > 1. for p in endpoints))
                        for vertex in endpoints:
                            self.assertAlmostEqual(local(vertex.center()).dot(U), sign*3., places=7)
                        for t in (0., .13, .57, .81, 1.):
                            p = edge.position_at(t)
                            self.assertLess(cad.Vertex(*p).distance_to(torus), 2.e-6)
                            self.assertLess(cad.Vertex(*p).distance_to(plate), 2.e-6)
                            self.assertAlmostEqual((local(p) - branch*2.*V).length, 8., places=7)
                    reverse = cad.Face.make_rect(end - start, 22., cad.Plane(
                        (start + end)*.5*U, x_dir=U, z_dir=-N)).moved(pose)
                    flipped = exact_inclined_torus_one_contact(reverse, torus)
                    group_fixture.assert_same_named_geometry(tuple((part.role, part.edge) for part in pair),
                                                             tuple((part.role, part.edge) for part in flipped))

    def test_incomplete_endpoint_double_and_misaligned_crossings_refuse_exact_new_mode(self):
        torus = reference.wall(cad.Solid.make_torus(8., 2.))
        with self.assertRaisesRegex(ValueError, 'shared tangencies'):
            exact_inclined_torus_sections(torus, rectangle(3., 9.))
        with self.assertRaisesRegex(ValueError, 'must be complete'):
            exact_inclined_torus_crossing(torus, rectangle(3., 9.))
        for plate, reason in (
            (rectangle(3., 9., center_v=6., height=10.), 'exactly one'),
            (rectangle(3., 9., center_v=5.5, height=11.), 'inside both arcs'),
            (rectangle(-11., 11., center_v=-3., height=16.), 'exactly one'),
            (rectangle(3., 9., offset=.001), 'pass through the torus center'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                exact_inclined_torus_one_contact(torus, plate)

    def test_same_count_switching_contact_loses_original_reference_and_archive_recovers(self):
        graph, (body, plate, same_plane, receiver) = layout()
        recipe, initial = section(graph, body, plate)
        self.assertEqual(recipe['section_roles'], roles('plus'))
        self.assertEqual(GroupSurfaceRepairPlan(recipe).settings, (INCLINED_TORUS_ONE_CONTACT, None))
        ids = tuple(name for name, _ in initial.edges)
        with self.assertRaisesRegex(ValueError, 'same crossing side'):
            validate_surface_projection({**recipe, 'section_roles': [roles('plus')[0], roles('minus')[1]]})
        with self.assertRaisesRegex(ValueError, 'same crossing side'):
            validate_surface_projection({**recipe, 'section_roles': roles('plus')[::-1]})
        graph.edit(receiver.id, parameters={**receiver.parameters, 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, same_plane.id, allow_reorient=True).graph
        original = graph.results[receiver.id]
        self.assertEqual(original.reference_section_curves, set(ids))
        self.assertAlmostEqual(original.profiles[0].area, math.pi)
        graph.set_parameters({'shift': '.2 mm'})
        live = graph.results[receiver.id].linked_edges
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertEqual(tuple(name for name, _ in live), ids)
        self.assertLess(live[0][1].length, initial.edges[0][1].length)
        graph.set_parameters({'shift': '-12 mm'})
        actual, _ = section(graph, body, plate)
        self.assertEqual(actual['section_roles'], roles('minus'))
        self.assertEqual(actual['section_topology'], recipe['section_topology'])
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(graph.results[receiver.id].unresolved_section_curves, set(ids))
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Torus one contact.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(snapshot) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], INCLINED_TORUS_ONE_CONTACT_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': INCLINED_TORUS_CROSSING_ARCHIVE})
            with ZipFile(snapshot, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, receiver.id))
        group_fixture.assert_same_named_geometry(initial.edges, opened.results[receiver.id].linked_edges)

    def test_native_russian_review_shows_shared_side_and_rolls_back_once(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, (body, slab, _, receiver) = layout()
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
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorusOneContact')
            old = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorusCrossing')
            self.assertIn('с одним пересечением', exact.text())
            exact.setChecked(True)
            self.assertFalse(old.isEnabled())
            session = editor.sketch_modifier
            session._picked_source = lambda: reference.selection(graph, body)[3]
            session._picked_target = lambda: reference.selection(graph, slab, planar=True)[3]
            editor._on_click()
            editor._on_click()
            self.assertTrue(panel.apply_button.isEnabled(), (statuses, session.preview_link))
            self.assertEqual(session.preview_link['direction_mode'], INCLINED_TORUS_ONE_CONTACT)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 2)
            self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                             [f'Наклонная дуга {i}, пересечение на стороне +U' for i in (1, 2)])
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
