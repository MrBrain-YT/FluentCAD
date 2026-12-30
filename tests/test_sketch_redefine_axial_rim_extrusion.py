"""Rebase the receiver on linked rims of an editable native Extrude cylinder."""
from math import pi
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.cylinder_axial_projection_link import CYLINDER_AXIAL_RIM_WITNESS, resolve_axial_rim_review
from UI.model.feature_graph import Feature, feature_dependencies, sketch_profile_witness
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_lines
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_redefine_axial_rim_projection as axial_fixture


def design(*, pinned_profile=True, annular=False):
    """Use a native profile and a named side independent of the receiving chart."""
    graph, _, source, receiver, raised, tilted, _, _, _, _ = axial_fixture.fixture()
    start = Feature.create('Плоскость цилиндра', 'datum_plane', {})
    contours = [{'type': 'circle', 'center': 'p', 'radius': 5.}]
    if annular:
        contours.append({'type': 'circle', 'center': 'p', 'radius': 2.})
    outline = Feature.create('Профиль цилиндра', 'planar_sketch',
                             {'points': {'p': [0., 0.]}, 'entities': contours}, start.id)
    graph = graph.inserting(0, [start, outline])
    profile = graph.results[outline.id]
    parameters = {'distance': 8., 'operation': 'new_body', 'profile_index': 0}
    if pinned_profile:
        parameters.update(profile_key=profile.profile_keys[0], profile_witness=sketch_profile_witness(profile, 0))
    cylinder = Feature.create('Цилиндр из эскиза', 'extrude', parameters, outline.id)
    graph = graph.inserting(2, [cylinder])
    result = graph.results[cylinder.id]
    face = next(i for i, face in enumerate(result.faces())
                if face.geom_type == cad.GeomType.CYLINDER and face.area > 200.)
    (key, _), = named_surface_projection_lines(graph.results[source.id])
    link, geometry = make_surface_projection(source.id, graph.results[source.id], key, cylinder.id, result, face,
                                             graph.body_names[cylinder.id], closest=True)
    params = graph.feature_step(receiver.id).parameters
    graph.edit(receiver.id, parameters={**params, 'links': [link]})
    return graph, outline, cylinder, source, receiver, raised, tilted, link, geometry


class RedefineAxialRimExtrusionTest(TestCase):
    assert_path = axial_fixture.RedefineAxialRimProjectionTest.assert_path

    def test_closed_profile_and_annulus_keep_native_outer_world_route_and_owner(self):
        for annular in (False, True):
            with self.subTest(annular=annular):
                graph, outline, cylinder, source, receiver, _, tilted, link, geometry = design(annular=annular)
                before = graph.to_data()
                self.assertEqual(len(geometry.edges), 3)
                original = graph.feature_step(receiver.id).parameters['links'][0]
                self.assertEqual(original[CYLINDER_AXIAL_RIM_WITNESS], link[CYLINDER_AXIAL_RIM_WITNESS])
                plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(plan.graph.feature_step(outline.id), graph.feature_step(outline.id))
                self.assertEqual(plan.graph.feature_step(cylinder.id), graph.feature_step(cylinder.id))
                self.assertEqual(feature_dependencies(plan.graph.feature_step(receiver.id)),
                                 {source.id, cylinder.id, tilted.id})
                self.assertAlmostEqual(plan.graph.results[cylinder.id].volume,
                                       8.*pi*(25. - (4. if annular else 0.)), places=6)
                self.assert_path(geometry.edges, plan.graph.results[receiver.id].linked_edges)
                with TemporaryDirectory() as work:
                    snapshot = Path(work) / 'Цилиндр из кругового эскиза.fcad'
                    save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                    reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), plan.graph.to_data())
                self.assert_path(geometry.edges, reopened.results[receiver.id].linked_edges)
                donors = dict(resolve_axial_rim_review(reopened, original, ('rim-lower', 'rim-upper')))
                parts = dict(zip(original['section_roles'], (edge for _, edge in geometry.edges), strict=True))
                heights = []
                for role, name in (('rim-lower', 'inside-bottom'), ('rim-upper', 'inside-top')):
                    rim = donors[role]
                    point = rim.position_at(.71)
                    self.assertAlmostEqual(point.X**2 + point.Y**2, 25., places=7)
                    heights.append(point.Z)
                    for station in (0., .23, .79, 1.):
                        real = parts[name].position_at(station)
                        self.assertLess(rim.distance_to(cad.Vertex(*real)), 2.e-7)
                for actual, expected in zip(sorted(heights), (0., 8.), strict=True):
                    self.assertAlmostEqual(actual, expected, places=7)

    def test_legacy_extrusion_index_alone_is_not_an_independent_profile_witness(self):
        graph, _, _, _, receiver, raised, _, _, path = design(pinned_profile=False)
        self.assert_path(path.edges, graph.results[receiver.id].linked_edges)
        baseline = graph.to_data()
        for call in (lambda: compatible_redefine_planes(graph, receiver.id, allow_reorient=True),
                     lambda: redefine_sketch_plane(graph, receiver.id, raised.id, allow_reorient=True)):
            with self.assertRaisesRegex(ValueError, 'original independent cylinder rims'):
                call()
        self.assertEqual(graph.to_data(), baseline)

    def test_russian_redefine_review_preserves_the_native_extrusion_link(self):
        if sys.platform.startswith('linux') and not os.getenv('DISPLAY'):
            self.skipTest('The VTK preview needs an X server on Linux.')
        from test_sketch_redefine_tilted_closest_paths import RedefineTiltedClosestPathTest

        graph, _, cylinder, source, receiver, raised, tilted, link, path = design()
        RedefineTiltedClosestPathTest._review_native_redefine(
            self, (graph, cylinder, source, receiver, tilted, raised, None, link, path))
