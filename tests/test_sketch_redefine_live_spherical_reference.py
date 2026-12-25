"""Redefine the receiving sketch while independent spherical references stay live."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_sketch_central_conic_sphere import fixture as conic_fixture
from test_sketch_central_spline_sphere import fixture as sphere_fixture, selection
from test_sketch_central_spline_sphere_trim import trimmed_fixture
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, trimmed=False, extrusion=False):
    graph, sphere, source, receiver = (trimmed_fixture if trimmed else sphere_fixture)()
    target = graph.feature_step(source.id).input_id
    link, _ = make_surface_projection(*selection(graph, sphere, source), closest=True)
    graph.edit(receiver.id, parameters={
        'points': {'p': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'p', 'radius': 2.}],
        'links': [link],
    })
    extrude = None
    if extrusion:
        extrude = Feature.create('Body from local profile', 'extrude', {
            'profile_key': graph.results[receiver.id].profile_keys[0], 'distance': 3., 'operation': 'new_body',
        }, receiver.id)
        graph = graph.inserting(len(graph.features), [extrude])
    return graph, sphere, source, receiver, target, link, extrude


class RedefineSphericalReferenceTest(TestCase):
    def assert_same_native_world_arc(self, prior, after):
        self.assertEqual(prior.geom_type, cad.GeomType.CIRCLE)
        self.assertEqual(after.geom_type, prior.geom_type)
        self.assertEqual(after.is_forward, prior.is_forward)
        self.assertEqual(after.is_closed, prior.is_closed)
        self.assertAlmostEqual(after.radius, prior.radius, places=8)
        self.assertAlmostEqual(after.length, prior.length, places=8)
        for t in (0., .14, .29, .45, .73, .88, 1.):
            self.assertLess((prior.position_at(t) - after.position_at(t)).length, 2.e-8)

    def test_receiving_plane_can_become_coplanar_without_letting_arc_enter_profile(self):
        for trimmed in (False, True):
            with self.subTest(trimmed=trimmed):
                graph, sphere, source, receiver, target, link, _ = design(trimmed=trimmed)
                baseline = graph.to_data()
                original = graph.results[receiver.id]
                (name, old_arc), = original.linked_edges
                self.assertIn(name, original.off_plane_edge_names)
                self.assertIn(target, [choice.identifier for choice in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True)])
                plan = redefine_sketch_plane(graph, receiver.id, target, allow_reorient=True)
                self.assertEqual(plan.fixed_live_curves, (name,))
                self.assertFalse(plan.fixed_curves)
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                (saved,) = plan.graph.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved, graph.feature_step(receiver.id).parameters['links'][0])
                self.assertEqual({key: value for key, value in saved.items() if key != 'fallback'}, link)
                self.assertEqual(saved['fallback']['space'], 'model')
                self.assertEqual(plan.graph.feature_step(source.id), graph.feature_step(source.id))
                self.assertEqual(plan.graph.feature_step(sphere.id), graph.feature_step(sphere.id))
                self.assertEqual(result.reference_section_curves, {name})
                self.assertNotIn(name, result.off_plane_edge_names)
                self.assertFalse(result.unresolved_section_curves)
                self.assertFalse(lost_projections(plan.graph, receiver.id))
                self.assertEqual(result.profile_keys, original.profile_keys)
                self.assertEqual(len(result.profiles), 1)
                self.assertAlmostEqual(result.profiles[0].area, math.pi * 4., places=8)
                (same_name, new_arc), = result.linked_edges
                self.assertEqual(same_name, name)
                self.assert_same_native_world_arc(old_arc, new_arc)
                self.assertEqual(graph.to_data(), baseline)

    def test_redefine_rotates_independent_extrusion_and_remains_live_after_archive_reopen(self):
        graph, sphere, source, receiver, target, link, extrusion = design(extrusion=True)
        old = graph.results[receiver.id]
        old_body = graph.results[extrusion.id].solids()[-1]
        plan = redefine_sketch_plane(graph, receiver.id, target, allow_reorient=True)
        self.assertEqual(plan.extrusions, (extrusion.name,))
        new = plan.graph.results[receiver.id]
        self.assertEqual(plan.graph.body_names[extrusion.id], graph.body_names[extrusion.id])
        body = plan.graph.results[extrusion.id].solids()[-1]
        expected = new.plane.from_local_coords(old.plane.to_local_coords(old_body.center()))
        np.testing.assert_allclose(tuple(body.center()), tuple(expected), atol=1.e-7)
        self.assertAlmostEqual(body.volume, math.pi * 12., places=8)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Fixed live reference after redefining plane.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        reopened.set_parameters({'rad': 7., 'shift': 0.})
        current, = reopened.results[receiver.id].linked_edges
        self.assertEqual(current[0], plan.fixed_live_curves[0])
        (saved,) = reopened.feature_step(receiver.id).parameters['links']
        self.assertEqual({key: value for key, value in saved.items() if key != 'fallback'}, link)
        self.assertEqual(saved['fallback']['space'], 'model')
        self.assertAlmostEqual(current[1].length, 7. * math.pi / 2., places=8)
        self.assertAlmostEqual(reopened.results[extrusion.id].solids()[-1].volume, math.pi * 12., places=8)

    def test_lost_spherical_arc_and_other_live_projection_modes_are_not_promoted(self):
        graph, _, _, receiver, target, link, _ = design()
        graph.set_parameters({'rad': 5., 'shift': .5})
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, link['id'])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(graph, receiver.id, target, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        other, sphere, src, dest = conic_fixture()
        original_recipe, _ = make_surface_projection(*selection(other, sphere, src), closest=True)
        other.edit(dest.id, parameters={'entities': [], 'links': [original_recipe]})
        unsupported_target = other.feature_step(src.id).input_id
        with self.assertRaisesRegex(ValueError, 'included, or intersection'):
            redefine_sketch_plane(other, dest.id, unsupported_target, allow_reorient=True)

    def test_dialog_review_names_fixed_live_geometry_and_cancel_is_transactional(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, target, _, _ = design()
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, preview=previews.append,
                                           translate=lang.text)
        self.addCleanup(dialog.deleteLater)
        baseline = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertTrue(dialog.plan.fixed_live_curves)
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        self.assertIs(previews[-1], dialog.plan)
        self.assertEqual(graph.to_data(), baseline)
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), baseline)

        accepted = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=lang.text)
        self.addCleanup(accepted.deleteLater)
        accepted.allow_reorient.setChecked(True)
        accepted.plane.setCurrentIndex(accepted.plane.findData(target))
        self.assertTrue(accepted.confirm.isEnabled())
        QtTest.QTest.mouseClick(accepted.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(accepted.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(accepted.plan.graph.feature_step(receiver.id).input_id, target)
        self.assertEqual(graph.to_data(), baseline)
