"""Both axial ends retain separate rim arcs around the exact interior spline."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylinder_spatial_spline as source_fixture
import test_cylinder_spatial_spline_clamp as native_fixture
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_TWO_RIMS, CYLINDER_SPATIAL_SPLINE_TWO_RIMS_ARCHIVE, nearest_spatial_spline_with_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-lower-rim', 'cylinder-spatial-rail', 'cylinder-upper-rim')
TYPES = ('CIRCLE', 'BEZIER', 'CIRCLE')


def layout():
    graph, stock, datum, source, receiver, key, index = source_fixture.fixture()
    position = math.sqrt(89.)
    datum = replace(datum, parameters={**datum.parameters, 'origin': [0., 0., -1.],
                                       'normal': [0., -5./position, 8./position]})
    points = {'a': [8., 0.], 'b': [8., .5*position], 'c': [6., position]}
    source = replace(source, parameters={**source.parameters, 'points': points})
    return graph.replacing_many({datum.id: datum, source.id: source}), stock, datum, source, receiver, key, index


class CylinderSpatialSplineTwoRimsTest(TestCase):
    def test_exact_three_pieces_join_at_both_nearest_contacts_in_both_directions(self):
        for pose in (cad.Location(), cad.Pos(-2., 4., 7.) * cad.Rot(-38., 28., 44.)):
            for reverse in (False, True):
                with self.subTest(pose=pose, reverse=reverse):
                    unbounded = source_fixture.source_curve(z_scale=5.).translate((0., 0., -2.))
                    if reverse:
                        unbounded = unbounded.reversed()
                    target = source_fixture.sector_face().moved(pose)
                    source = unbounded.moved(pose)
                    result = nearest_spatial_spline_with_rim(source, target, two_rims=True)
                    self.assertEqual(result.roles, ROLES[::-1] if reverse else ROLES)
                    self.assertEqual(tuple(edge.geom_type.name for edge in result.edges), TYPES)
                    self.assertTrue(all(edge.is_valid and not edge.is_closed for edge in result.edges))
                    for joint, (left, right) in zip((.2, .8), zip(result.edges, result.edges[1:]), strict=True):
                        t = (1.-joint if reverse else joint)/2.
                        z = 3. if t > .25 else 0.
                        contact = cad.Vertex(5.*(1.-t*t)/(1.+t*t), 10.*t/(1.+t*t), z).moved(pose).center()
                        self.assertLess((left.position_at(1.)-contact).length, 1.e-7)
                        self.assertLess((right.position_at(0.)-contact).length, 1.e-7)
                    for i in range(31):
                        u = i/30.
                        t = (1.-u if reverse else u)/2.
                        z = -1.+10.*t
                        point = cad.Vertex(5.*(1.-t*t)/(1.+t*t), 10.*t/(1.+t*t), min(3., max(0., z))).moved(pose)
                        raw = cad.Vertex(8.*(1.-t*t), 16.*t, z).moved(pose)
                        self.assertLess(min(edge.distance_to(point) for edge in result.edges), 2.e-8)
                        self.assertAlmostEqual(target.distance_to(raw), (raw.center()-point.center()).length, places=7)

    def test_prior_single_rim_recipe_cannot_change_count_and_degenerate_contacts_fail(self):
        target = source_fixture.sector_face()
        both = source_fixture.source_curve(z_scale=5.).translate((0., 0., -2.))
        with self.assertRaisesRegex(ValueError, 'cross exactly one'):
            nearest_spatial_spline_with_rim(both, target)
        for raw, reason in (
                (source_fixture.source_curve(z_scale=3.), 'both opposite'),
                (source_fixture.source_curve(z_scale=5.).translate((0., 0., 4.)), 'both opposite'),
                (source_fixture.source_curve(z_scale=3.00000010).translate((0., 0., -1.00000005)), 'too close'),
                (source_fixture.source_curve(dy=.08, z_scale=5.).translate((0., 0., -2.)), 'radial distance')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                nearest_spatial_spline_with_rim(raw, target, two_rims=True)

    def test_live_archive_keeps_both_rims_order_and_rejects_reversing_recipe(self):
        graph, stock, datum, source, receiver, key, index = layout()
        draft, exact = source_fixture.project(graph, stock, source, key, index)
        names = tuple(name for name, _ in exact.edges)
        self.assertEqual(draft['direction_mode'], CYLINDER_SPATIAL_SPLINE_TWO_RIMS)
        self.assertEqual(draft['section_roles'], list(ROLES))
        with self.assertRaisesRegex(ValueError, 'both opposite rims'):
            validate_surface_projection({**draft, 'section_roles': [ROLES[0], ROLES[1], ROLES[0]]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [draft]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact both cylinder rims.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_TWO_RIMS_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            old = Path(work, 'Unsupported both rim archive.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., -.6]})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        self.assertLess(opened.results[receiver.id].linked_edges[0][1].length, exact.edges[0][1].length)
        candidate, _ = source_fixture.project(opened, stock, source, key, index, preserve_cylinder_spatial_two_rims=True)
        self.assertEqual(candidate['section_roles'], list(ROLES))
        normal = list(datum.parameters['normal'])
        normal[1] *= -1.
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 4.], 'normal': normal})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, draft['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        reversed_link, _ = source_fixture.project(opened, stock, source, key, index)
        self.assertEqual(reversed_link['section_roles'], list(ROLES[::-1]))
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., .5]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'both opposite'):
            source_fixture.project(opened, stock, source, key, index, preserve_cylinder_spatial_two_rims=True)

    def test_native_russian_three_piece_preview_applies_once_and_undoes(self):
        native_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_TWO_RIMS, TYPES, ROLES,
            ('Нижняя кромка цилиндра', 'Пространственный сплайн на цилиндре', 'Верхняя кромка цилиндра'),
        )
