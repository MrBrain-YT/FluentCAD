"""Ambiguous projected boxes need not hide independently identified native arcs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_sphere_plane_section import SPHERE_PLANE_ARCS_SECTION, exact_sphere_plane_arcs
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, intersect_trimmed_faces, rebuild_surface_projection,
    same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_intersection_groups import group_section_pieces
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.tracked_generic_spherical_arcs import (
    TRACKED_GENERIC_SPHERICAL_ARCS, TRACKED_GENERIC_SPHERICAL_ARCS_ARCHIVE, tracked_spherical_arc_geometry,
)
from test_exact_sphere_plane_arcs import N, SECTORS, fixture, link_for, perforated, selection
from test_round_face_modifications import _frozen


def owned_faces(graph, sphere, plate):
    source, target = selection(graph, sphere), selection(graph, plate, planar=True)
    return source[1].faces()[source[3]], target[1].faces()[target[3]]


class TrackedGenericSphericalArcsTest(TestCase):
    def assert_order(self, named, roles, first, second):
        oracle = {arc.role: arc.edge for arc in exact_sphere_plane_arcs(first, second)}
        for (_, edge), role in zip(named, roles, strict=True):
            owner, _, orientation = role.partition('|')
            expected = oracle[owner]
            self.assertAlmostEqual(expected.length, edge.length, places=6)
            for t in (0., .19, .5, .81, 1.):
                self.assertLess((edge.position_at(t) - expected.position_at(
                    t if orientation == 'forward' else 1.-t)).length, 2.e-6)

    def test_generic_refusal_is_replaced_only_by_bijective_preservation_of_native_arcs(self):
        graph, sphere, plate, _ = fixture()
        first, second = owned_faces(graph, sphere, plate)
        raw = intersect_trimmed_faces(first, second)
        with self.assertRaisesRegex(ValueError, 'cannot be distinguished on the source plane'):
            group_section_pieces(raw, cad.Plane.XY)
        with self.assertRaisesRegex(ValueError, 'cannot be distinguished on the source plane'):
            link_for(graph, sphere, plate, link_id='legacy-untracked')
        link, geometry = link_for(graph, sphere, plate)
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_SPHERICAL_ARCS)
        self.assertEqual([role.partition('|')[0] for role in link['section_roles']], SECTORS)
        self.assertEqual(tuple(name for name, _ in geometry.edges), tuple(
            f"{link['id']}:section:{index}:1" for index in (1, 2, 3)))
        self.assert_order(geometry.edges, link['section_roles'], first, second)
        roles, witness = tracked_spherical_arc_geometry(link['id'], raw, first, second, canonical=True)
        for _, piece in witness.edges:
            self.assertEqual(sum(piece.is_same(edge) for edge in raw), 1)
        shuffled = [edge.reversed() for edge in raw[::-1]]
        rerouted, shown = tracked_spherical_arc_geometry(link['id'], shuffled, first, second, roles=roles)
        self.assertEqual(rerouted, roles)
        self.assert_order(shown.edges, roles, first, second)
        exact, _ = link_for(graph, sphere, plate, exact_sphere_plane_arcs=True)
        self.assertEqual(exact['direction_mode'], SPHERE_PLANE_ARCS_SECTION)
        self.assertFalse(same_surface_projection(link, exact))
        self.assertTrue(same_surface_projection(link, link_for(graph, sphere, plate)[0]))

    def test_body_station_edits_keep_directed_roles_then_refuse_seam_split_and_recover(self):
        graph, sphere, plate, sketch = fixture()
        link, initial = link_for(graph, sphere, plate)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        names = tuple(name for name, _ in initial.edges)
        for shift in (-1.2, -.8, .4, 1.2):
            graph.set_parameters({'shift': shift})
            self.assertFalse(lost_projections(graph, sketch.id))
            first, second = owned_faces(graph, sphere, plate)
            rebuilt = rebuild_surface_projection(link, graph.results[sphere.id], graph.results[plate.id],
                                                 graph.body_names[plate.id], source_names=graph.body_names[sphere.id])
            self.assertEqual(tuple(name for name, _ in rebuilt.edges), names)
            self.assert_order(rebuilt.edges, link['section_roles'], first, second)
        last = tuple(tuple(edge.position_at(.5)) for _, edge in rebuilt.edges)
        graph.set_parameters({'shift': -1.6})
        rows = lost_projections(graph, sketch.id)
        self.assertEqual(len(rows), 1)
        self.assertIn('directed spherical arcs', rows[0].issue)
        self.assertTrue(rows[0].can_group_relink)
        cache = graph.feature_step(sketch.id).parameters['links'][0]['fallback']
        self.assertEqual(len(cache['edges']), 3)
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Spherical seam cutoff.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), graph.to_data())
        self.assertTrue(lost_projections(opened, sketch.id))
        self.assertEqual(opened.feature_step(sketch.id).parameters['links'][0]['fallback'], cache)
        opened.set_parameters({'shift': 0.})
        self.assertFalse(lost_projections(opened, sketch.id))
        first, second = owned_faces(opened, sphere, plate)
        saved = opened.feature_step(sketch.id).parameters['links'][0]
        self.assertEqual(saved['section_roles'], link['section_roles'])
        self.assertNotEqual(saved['fallback'], cache)
        restored = rebuild_surface_projection(saved, opened.results[sphere.id], opened.results[plate.id],
                                              opened.body_names[plate.id], source_names=opened.body_names[sphere.id])
        self.assert_order(restored.edges, link['section_roles'], first, second)
        self.assertNotEqual(tuple(tuple(edge.position_at(.5)) for _, edge in restored.edges), last)

    def test_explicit_repair_preserves_roles_and_archive_refuses_downgrade(self):
        graph, sphere, plate, sketch = fixture()
        replacement_plate = _frozen(cad.Solid.extrude(perforated(), -.3*N))
        graph = graph.inserting(len(graph.features) - 1, [replacement_plate])
        old, _ = link_for(graph, sphere, plate)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [old]})
        graph.set_parameters({'shift': -1.6})
        self.assertTrue(lost_projections(graph, sketch.id))
        session = SimpleNamespace(source=selection(graph, sphere)[3], face_pair=True,
                                  source_id=sphere.id, target_id=replacement_plate.id, repair_id=old['id'],
                                  original_mode=TRACKED_GENERIC_SPHERICAL_ARCS, locked_section_source=None,
                                  original_sphere_pair=None, original_round_slot_topology=None,
                                  original_plate_section=None, original_cone_window_section=None,
                                  original_bounded_spline=False,
                                  original_round_recipe=(old['section_topology'], old['section_roles'], None))
        replacement, proof = SketchSurfaceProjectionSession._build_link(
            session, selection(graph, replacement_plate, planar=True)[3], graph,
            TRACKED_GENERIC_SPHERICAL_ARCS, None)
        candidate = relink_lost_projection(graph, sketch.id, old['id'], replacement, proof)
        self.assertFalse(lost_projections(candidate, sketch.id))
        self.assertEqual(candidate.feature_step(sketch.id).parameters['links'][0]['section_roles'],
                         old['section_roles'])
        for bad in ([old['section_roles'][0]]*3, [role+'!' for role in old['section_roles']]):
            with self.assertRaisesRegex(ValueError, 'distinct directed'):
                validate_surface_projection({**old, 'section_roles': bad})
        with TemporaryDirectory() as work:
            snapshot, downgrade = (Path(work) / name for name in ('Tracked arcs.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, candidate.latest_solid, [], [], feature_graph=candidate)
            self.assertEqual(load_snapshot(snapshot, include_feature_graph=True)[-1].to_data(), candidate.to_data())
            with ZipFile(snapshot) as reader, ZipFile(downgrade, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], TRACKED_GENERIC_SPHERICAL_ARCS_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(downgrade)


class TrackedGenericSphericalArcsPanelTest(TestCase):
    def test_standard_two_face_review_shows_directed_arcs_without_exact_mode_and_saves_once(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        from test_zz_sketch_intersection_groups import SectionReviewControlsTest as Fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, source, target, sketch = fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, errors = Fixture.owner(self, manager)
        baseline = graph.to_data()
        Fixture.choose(self, owner, source, target, second_title='Choose the Second Solid')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePlaneArcs')
        session._picked_source = lambda: selection(graph, source)[3]
        session._picked_target = lambda: selection(graph, target, planar=True)[3]
        manager._on_click()
        manager._on_click()
        self.assertIsNotNone(exact)
        self.assertFalse(exact.isChecked())
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(len(session.review_rows), 3)
        review = panel.findChild(SketchIntersectionReview)
        for index, (role, sector) in enumerate(zip(session.preview_link['section_roles'], (2, 5, 7), strict=True)):
            label = review.rows.topLevelItem(index).text(0)
            direction = 'Forward' if role.endswith('|forward') else 'Reverse'
            self.assertEqual(label, f'Tracked spherical arc, sector {sector} · {direction} arc direction')
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied, = manager.history_edit_graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(applied['direction_mode'], TRACKED_GENERIC_SPHERICAL_ARCS)
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 3)
        self.assertFalse(errors)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
