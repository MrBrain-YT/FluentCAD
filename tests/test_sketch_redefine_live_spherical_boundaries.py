"""Rebase only the receiving plane of exact stationary spherical Closest Point paths."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_live_spherical_reference as reference_checks
from test_sketch_central_spline_sphere import selection
from test_sketch_central_spline_sphere_rim import UPPER_POINTS, rim_fixture
from test_sketch_central_spline_sphere_sector_rim import fixture_for_rim
from test_sketch_central_spline_sphere_mixed import mixed_fixture
from test_sketch_central_spline_sphere_sector_mixed import fixture_for_sector
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_LOWER_RIM, CENTRAL_SPLINE_SPHERE_MIXED,
    CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import (
    compatible_redefine_face_supports, compatible_redefine_later_datums, compatible_redefine_later_surfaces,
    compatible_redefine_origin_supports, compatible_redefine_planes, compatible_redefine_surface_supports,
    redefine_sketch_plane, redefine_sketch_plane_from_origin,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def receiving_design(make):
    graph, sphere, source, receiver = make()
    link, geometry = make_surface_projection(*selection(graph, sphere, source), closest=True)
    graph.edit(receiver.id, parameters={
        'points': {'p': [11., 0.]},
        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
        'links': [link],
    })
    rim = Feature.create('Plane through the exact lower rim', 'datum_plane',
                         {'origin': [0., 0., 5. * math.sin(math.radians(-15.))]})
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(position, [rim])
    return graph, sphere, source, receiver, rim, link, geometry


class RedefineLiveSphericalBoundariesTest(TestCase):
    assert_same_native_world_arc = reference_checks.RedefineSphericalReferenceTest.assert_same_native_world_arc

    def test_exact_rim_and_mixed_references_never_enter_a_now_coincident_profile(self):
        for create, mode, count in ((rim_fixture, CENTRAL_SPLINE_SPHERE_LOWER_RIM, 1),
                                    (fixture_for_rim, CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM, 1),
                                    (mixed_fixture, CENTRAL_SPLINE_SPHERE_MIXED, 2),
                                    (fixture_for_sector, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED, 2)):
            with self.subTest(mode=mode):
                graph, sphere, source, receiver, datum, recipe, geometry = receiving_design(create)
                prior = graph.results[receiver.id]
                baseline = graph.to_data()
                self.assertEqual(recipe['direction_mode'], mode)
                self.assertEqual(len(prior.linked_edges), count)
                self.assertIn(datum.id, {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id)})
                plan = redefine_sketch_plane(graph, receiver.id, datum.id)
                names = tuple(name for name, _ in geometry.edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assertEqual(result.reference_section_curves, set(names))
                self.assertNotIn(names[-1], result.off_plane_edge_names)
                if count == 2:
                    self.assertIn(names[0], result.off_plane_edge_names)
                self.assertFalse(result.unresolved_section_curves)
                self.assertEqual(result.profile_keys, prior.profile_keys)
                self.assertAlmostEqual(result.profiles[0].area, math.pi * 1.5**2, places=8)
                retained, = plan.graph.feature_step(receiver.id).parameters['links']
                self.assertEqual(retained, graph.feature_step(receiver.id).parameters['links'][0])
                for step in (source, sphere):
                    self.assertEqual(graph.feature_step(step.id), plan.graph.feature_step(step.id))
                for (before_name, old), (after_name, new) in zip(prior.linked_edges, result.linked_edges, strict=True):
                    self.assertEqual(before_name, after_name)
                    self.assert_same_native_world_arc(old, new)
                self.assertEqual(graph.to_data(), baseline)

    def test_reopened_rim_pipe_stays_named_and_driven_by_source_not_receiving_plane(self):
        graph, _, source, receiver, datum, _, geometry = receiving_design(rim_fixture)
        (name, _), = geometry.edges
        pipe = Feature.create('Tube on the live spherical rim', 'pipe', {
            'path': [[receiver.id, f'derived:{name}']], 'size': .2,
        }, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
        old_volume = graph.results[pipe.id].volume
        plan = redefine_sketch_plane(graph, receiver.id, datum.id)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertFalse(plan.pipes)
        self.assertEqual(plan.graph.body_names[pipe.id], graph.body_names[pipe.id])
        self.assertAlmostEqual(plan.graph.results[pipe.id].volume, old_volume, places=8)
        self.assertEqual(plan.graph.feature_step(pipe.id).parameters[FIXED_SECTION_PIPE_AXIS], [0., 0., 1.])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Rim reference and stationary pipe.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        source_step = reopened.feature_step(source.id)
        reopened.edit(source.id, parameters={**source_step.parameters, 'points': {
            **source_step.parameters['points'], 'p0': [.6, 2.],
        }})
        self.assertFalse(lost_projections(reopened, receiver.id))
        self.assertEqual(reopened.results[receiver.id].linked_edges[0][0], name)
        self.assertEqual(reopened.feature_step(receiver.id).input_id, datum.id)
        self.assertLess(reopened.results[pipe.id].volume, old_volume)
        reopened.edit(source.id, parameters=source_step.parameters)
        self.assertAlmostEqual(reopened.results[pipe.id].volume, old_volume, places=8)

    def test_stale_mixed_paths_still_refuse_and_never_appear_as_usable_profiles(self):
        graph, _, source, receiver, datum, recipe, geometry = receiving_design(fixture_for_sector)
        prior = graph.feature_step(source.id)
        names = {name for name, _ in geometry.edges}
        graph.edit(source.id, parameters={**prior.parameters,
                    'points': {f'p{i}': list(point) for i, point in enumerate(UPPER_POINTS)}})
        current = graph.results[receiver.id]
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(current.unresolved_section_curves, names)
        self.assertFalse({f'derived:{name}' for name in names} & dict(named_surface_projection_curves(current)).keys())
        self.assertEqual(len(current.profiles), 1)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiver.id, datum.id)
        self.assertEqual(graph.to_data(), baseline)
        graph.edit(source.id, parameters=prior.parameters)
        self.assertEqual(redefine_sketch_plane(graph, receiver.id, datum.id).fixed_live_curves,
                         tuple(name for name, _ in geometry.edges))

    def test_other_support_routes_are_not_offered_or_implicitly_enabled(self):
        graph, _, _, receiver, datum, _, _ = receiving_design(rim_fixture)
        baseline = graph.to_data()
        self.assertTrue(compatible_redefine_planes(graph, receiver.id))
        self.assertEqual(compatible_redefine_origin_supports(graph, receiver.id), ())
        self.assertEqual(compatible_redefine_face_supports(graph, receiver.id), ())
        self.assertEqual(compatible_redefine_surface_supports(graph, receiver.id, visible_ids=()), ())
        self.assertEqual(compatible_redefine_later_datums(graph, receiver.id), ())
        self.assertEqual(compatible_redefine_later_surfaces(graph, receiver.id, visible_ids=()), ())
        with self.assertRaisesRegex(ValueError, 'included, or intersection'):
            redefine_sketch_plane_from_origin(graph, receiver.id, 'XY')
        self.assertEqual(graph.to_data(), baseline)
        self.assertTrue(redefine_sketch_plane(graph, receiver.id, datum.id).fixed_live_curves)

    def test_russian_review_is_read_only_until_accept_and_lists_fixed_curves(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, datum, _, _ = receiving_design(fixture_for_sector)
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        seen = []
        baseline = graph.to_data()
        for accept in (False, True):
            dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, preview=seen.append, translate=lang.text)
            self.addCleanup(dialog.deleteLater)
            self.assertTrue(dialog.use_origin.isHidden())
            self.assertTrue(dialog.use_later.isHidden())
            dialog.plane.setCurrentIndex(dialog.plane.findData(datum.id))
            self.assertIs(seen[-1], dialog.plan)
            self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
            self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
            self.assertEqual(len(dialog.plan.fixed_live_curves), 2)
            if accept:
                QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
                self.assertEqual(dialog.plan.graph.feature_step(receiver.id).input_id, datum.id)
            else:
                dialog.reject()
                self.assertIsNone(seen[-1])
            self.assertEqual(graph.to_data(), baseline)
