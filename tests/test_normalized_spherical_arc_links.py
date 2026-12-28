"""Opt-in seam normalization preserves exact arc links and dependent pipes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.project_to_surface import same_surface_projection
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spherical_seam_normalization import SPHERICAL_SEAM_NORMALIZED_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCHIVE
from UI.model.tracked_generic_spherical_arcs import TRACKED_GENERIC_SPHERICAL_ARCS
from test_exact_sphere_plane_arcs import N, fixture, link_for, perforated, selection
from test_round_face_modifications import _frozen
from test_tracked_generic_cylinder_rails import attach_pipe
import test_zz_sketch_intersection_groups as group_fixture
import test_sketch_scene_constraints as viewport_fixture


class NormalizedSphericalArcLinksTest(TestCase):
    def test_explicit_mode_keeps_pipe_live_through_seam_but_refuses_real_sector_changes(self):
        graph, sphere, plate, receiver = fixture()
        ordinary, _ = link_for(graph, sphere, plate)
        normalized, geometry = link_for(graph, sphere, plate, normalize_spherical_seams=True)
        self.assertEqual(ordinary['direction_mode'], TRACKED_GENERIC_SPHERICAL_ARCS)
        self.assertEqual(normalized['direction_mode'], SPHERICAL_SEAM_NORMALIZED_ARCS)
        self.assertFalse(same_surface_projection(normalized, ordinary))
        with self.assertRaisesRegex(ValueError, 'one exact face section mode'):
            link_for(graph, sphere, plate, exact_sphere_plane_arcs=True, normalize_spherical_seams=True)
        with self.assertRaisesRegex(ValueError, 'reviewed spherical arc order'):
            link_for(graph, sphere, plate, link_id=normalized['id'], normalize_spherical_seams=True)
        named = next(name for (name, _), role in zip(geometry.edges, normalized['section_roles'], strict=True)
                     if role.startswith('sphere-plane-sector-7:1'))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [normalized]})
        graph, pipe = attach_pipe(graph, receiver, named)
        body_ids = graph.body_names[pipe.id]
        path = graph.feature_step(pipe.id).parameters['path']
        for shift in (-1.6, -.8, -1.6, 1.2):
            graph.set_parameters({'shift': shift})
            arc = dict(graph.results[receiver.id].linked_edges)[named]
            self.assertFalse(lost_projections(graph, receiver.id))
            self.assertEqual(arc.geom_type, cad.GeomType.CIRCLE)
            self.assertAlmostEqual(graph.results[pipe.id].volume, math.pi*.2**2*arc.length, places=6)
            self.assertEqual(graph.body_names[pipe.id], body_ids)
            self.assertEqual(graph.feature_step(pipe.id).parameters['path'], path)
        graph.set_parameters({'shift': 1.6})
        lost, = lost_projections(graph, receiver.id)
        self.assertIn('change the identified spherical arc sectors', lost.issue)
        self.assertIn(pipe.id, graph.blocked)
        self.assertNotIn(pipe.id, graph.results)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['section_roles'],
                         normalized['section_roles'])
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Joined seam Pipe.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertIn(pipe.id, opened.blocked)
            opened.set_parameters({'shift': -1.6})
            self.assertFalse(opened.blocked)
            self.assertEqual(opened.body_names[pipe.id], body_ids)
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], SPHERICAL_SEAM_NORMALIZED_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)

    def test_reviewed_replacement_must_keep_mode_order_and_orientation(self):
        graph, sphere, plate, receiver = fixture()
        alternative = _frozen(cad.Solid.extrude(perforated(), -.3*N))
        graph = graph.inserting(len(graph.features) - 1, [alternative])
        old, _ = link_for(graph, sphere, plate, normalize_spherical_seams=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [old]})
        graph.set_parameters({'shift': 1.6})
        self.assertTrue(lost_projections(graph, receiver.id))
        wrong, geometry = link_for(graph, sphere, alternative, link_id=old['id'], exact_sphere_plane_arcs=True)
        with self.assertRaisesRegex(ValueError, 'projection direction and mode'):
            relink_lost_projection(graph, receiver.id, old['id'], wrong, geometry)
        session = SimpleNamespace(source=selection(graph, sphere)[3], face_pair=True,
                                  source_id=sphere.id, target_id=alternative.id, repair_id=old['id'],
                                  original_mode=SPHERICAL_SEAM_NORMALIZED_ARCS, locked_section_source=None,
                                  original_sphere_pair=None, original_round_slot_topology=None,
                                  original_plate_section=None, original_cone_window_section=None,
                                  original_bounded_spline=False,
                                  original_round_recipe=(old['section_topology'], old['section_roles'], None))
        replacement, proof = SketchSurfaceProjectionSession._build_link(
            session, selection(graph, alternative, planar=True)[3], graph, SPHERICAL_SEAM_NORMALIZED_ARCS, None)
        self.assertEqual(replacement['section_roles'], old['section_roles'])
        repaired = relink_lost_projection(graph, receiver.id, old['id'], replacement, proof)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assertTrue(lost_projections(graph, receiver.id))


class NormalizedSphericalArcPanelTest(TestCase):
    def test_native_checkbox_is_opt_in_and_previews_joined_arcs_without_touching_graph(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, source, target, receiver = fixture()
        graph.set_parameters({'shift': -1.6})
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = group_fixture.SectionReviewControlsTest.owner(self, manager)
        group_fixture.SectionReviewControlsTest.choose(self, owner, source, target, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        normalize = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairNormalizeSphericalSeams')
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePlaneArcs')
        self.assertIsNotNone(normalize)
        self.assertFalse(normalize.isChecked())
        session._picked_source = lambda: selection(graph, source)[3]
        session._picked_target = lambda: selection(graph, target, planar=True)[3]
        manager._on_click()
        manager._on_click()
        self.assertFalse(session.preview_links)
        self.assertFalse(session.confirm())
        self.assertEqual(graph.to_data(), before)
        normalize.setChecked(True)
        self.assertFalse(exact.isEnabled())
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], SPHERICAL_SEAM_NORMALIZED_ARCS)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 3)
        self.assertEqual(graph.to_data(), before)
        normalize.setChecked(False)
        self.assertFalse(session.preview_links)
        self.assertFalse(session.confirm())
        self.assertEqual(graph.to_data(), before)
        self.assertTrue(exact.isEnabled())
        normalize.setChecked(True)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(applied['direction_mode'], SPHERICAL_SEAM_NORMALIZED_ARCS)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
