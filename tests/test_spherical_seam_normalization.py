"""Finite certified raw angular coverage and dependent spherical-arc Pipe."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.project_to_surface import intersect_trimmed_faces
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spherical_seam_normalization import certify_spherical_seam_coverage, normalized_spherical_arc_geometry
from test_exact_sphere_plane_arcs import SECTORS, fixture, link_for
from test_tracked_generic_cylinder_rails import attach_pipe
from test_tracked_generic_spherical_arcs import owned_faces


def scene_at(shift):
    graph, sphere, plate, _ = fixture()
    graph.set_parameters({'shift': shift})
    first, second = owned_faces(graph, sphere, plate)
    return first, second, tuple(intersect_trimmed_faces(first, second))


def subarc(edge, low, high):
    return cad.Edge.make_three_point_arc(*(edge.position_at(t) for t in (low, (low+high)*.5, high)))


class SphericalSeamNormalizationTest(TestCase):
    def test_occt_seam_split_reassembles_only_original_exact_angular_support(self):
        for shift, expected in ((-1.6, (1, 1, 2)), (0., (1, 1, 1)), (1.2, (1, 1, 1))):
            with self.subTest(shift=shift):
                first, second, pieces = scene_at(shift)
                result = certify_spherical_seam_coverage(pieces, first, second)
                self.assertEqual(tuple(len(item.fragments) for item in result), expected)
                self.assertEqual([item.role for item in result], SECTORS)
                self.assertEqual(sum(len(item.fragments) for item in result), len(pieces))
                for piece in pieces:
                    self.assertEqual(sum(part.is_same(piece) for row in result for part in row.fragments), 1)
                for row in result:
                    self.assertAlmostEqual(row.arc.length, sum(edge.length for edge in row.fragments), places=6)
                    self.assertEqual(len(row.seam_points), len(row.fragments)-1)
                    for spot in row.seam_points:
                        vertex = cad.Vertex(*spot)
                        self.assertLess(vertex.distance_to(row.arc), 2.e-6)
                        self.assertTrue(any(vertex.distance_to(edge) < 2.e-6 for edge in first.edges()
                            if BRep_Tool.IsClosed_s(edge.wrapped, first.wrapped)))
                reversed_pieces = tuple(piece.reversed() for piece in pieces[::-1])
                reversed_proof = certify_spherical_seam_coverage(reversed_pieces, second, first)
                self.assertEqual([item.role for item in reversed_proof], SECTORS)
                self.assertEqual([len(item.fragments) for item in reversed_proof], list(expected))

    def test_rejects_artificial_subdivision_nonseam_overlap_gap_and_genuine_topology_change(self):
        first, second, pieces = scene_at(-1.6)
        branches = certify_spherical_seam_coverage(pieces, first, second)
        first_edge = branches[0].fragments[0]
        other = tuple(edge for edge in pieces if not edge.is_same(first_edge))
        invalid = (
            (subarc(first_edge, 0., .5), subarc(first_edge, .5, 1.), *other),   # exact, but not a seam
            (subarc(first_edge, 0., .54), subarc(first_edge, .5, 1.), *other),  # overlap
            (subarc(first_edge, 0., .46), subarc(first_edge, .5, 1.), *other),  # gap
            (first_edge, first_edge, *other),                                  # duplicate
            other,                                                            # no owner coverage
            (*pieces, cad.Edge.make_line((0., 0., 0.), (1., 0., 0.))),
        )
        for collection in invalid:
            with self.subTest(count=len(collection)), self.assertRaisesRegex(ValueError, 'verified seam'):
                certify_spherical_seam_coverage(collection, first, second)
        a, b, changed = scene_at(1.6)
        # One planar opening no longer crosses the section at this station.
        # The new two-arc witness is not the old three-sector proof.
        current = certify_spherical_seam_coverage(changed, a, b)
        self.assertNotEqual([item.role for item in current], SECTORS)

    def test_requested_normalization_retains_saved_names_and_direction_not_changed_sectors(self):
        first, second, pieces = scene_at(-1.6)
        roles = [f'{SECTORS[2]}|reverse', f'{SECTORS[0]}|forward', f'{SECTORS[1]}|reverse']
        ordering, geometry, proof = normalized_spherical_arc_geometry('live', pieces, first, second, roles=roles)
        self.assertEqual(ordering, roles)
        self.assertEqual([name for name, _ in geometry.edges], [f'live:section:{i}:1' for i in (1, 2, 3)])
        source = {item.role: item.arc for item in proof}
        for (_, edge), role in zip(geometry.edges, roles, strict=True):
            owner, _, orientation = role.partition('|')
            expected = source[owner]
            for t in (0., .41, 1.):
                self.assertLess((edge.position_at(t) - expected.position_at(
                    t if orientation == 'forward' else 1.-t)).length, 2.e-8)
        first, second, changed = scene_at(1.6)
        with self.assertRaisesRegex(ValueError, 'change the identified spherical arc sectors'):
            normalized_spherical_arc_geometry('live', changed, first, second, roles=roles)

    def test_pipe_on_long_arc_follows_live_section_then_blocks_on_strict_generic_seam_loss(self):
        graph, sphere, plate, receiver = fixture()
        link, geometry = link_for(graph, sphere, plate)
        named = next(name for (name, _), role in zip(geometry.edges, link['section_roles'], strict=True)
                     if role.startswith('sphere-plane-sector-7:1'))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph, pipe = attach_pipe(graph, receiver, named)
        body_ids = graph.body_names[pipe.id]
        path = graph.feature_step(pipe.id).parameters['path']
        last = None
        for shift in (-1.2, .8, 1.2):
            graph.set_parameters({'shift': shift})
            result = graph.results[pipe.id]
            self.assertFalse(graph.blocked)
            self.assertEqual(graph.body_names[pipe.id], body_ids)
            self.assertEqual(graph.feature_step(pipe.id).parameters['path'], path)
            rail = dict(graph.results[receiver.id].linked_edges)[named]
            self.assertAlmostEqual(result.volume, math.pi*.2**2*rail.length, places=6)
            closed_end_caps = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE]
            self.assertEqual(len(closed_end_caps), 2)
            for t in (0., 1.):
                self.assertLess(min((face.center()-rail.position_at(t)).length for face in closed_end_caps), 2.e-6)
            last = tuple(rail.position_at(.5))
        graph.set_parameters({'shift': -1.6})
        self.assertIn(pipe.id, graph.blocked)
        self.assertNotIn(pipe.id, graph.results)
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, link['id'])
        self.assertLess((dict(graph.results[receiver.id].linked_edges)[named].position_at(.5)-cad.Vector(last)).length,
                        2.e-6)
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Block stale circular sweep.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertIn(pipe.id, opened.blocked)
        opened.set_parameters({'shift': 0.})
        self.assertFalse(opened.blocked)
        self.assertEqual(opened.feature_step(pipe.id).parameters['path'], path)
        self.assertEqual(opened.body_names[pipe.id], body_ids)
