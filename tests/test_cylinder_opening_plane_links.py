"""Opened-cylinder sections replay exact ordered ellipse parts, or stay lost."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_cylinder_opening_plane_section import CYLINDER_OPENING_PLANE_ARCHIVE, CYLINDER_OPENING_PLANE_SECTION
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_opening_plane_section import inclined
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


def open_wall():
    stock = cad.Solid.make_cylinder(5., 10.)
    cut = cad.Solid.make_cylinder(8., .8, angle=math.degrees(2.98 - .04))
    cut = cut.moved(cad.Pos(0., 0., 5.5) * cad.Rot(0., 0., math.degrees(.04)))
    return frozen('Complete band with rectangular window', stock.cut(cut))


def plate_solid(name, center, *, phase=1.5):
    plate = inclined(center, orientation=phase)
    return frozen(name, cad.Solid.extrude(plate, -plate.normal_at() * .2)), plate.normal_at()


def fixture():
    wall = open_wall()
    original, normal = plate_solid('Inclined plate', 5.)
    shifted = Feature.create('Shift inclined plate', 'move', {'translation': [0., 0., 'shift']}, original.id)
    repair, repair_normal = plate_solid('Replacement same ownership', 4.96)
    wrong, wrong_normal = plate_solid('Replacement opposite ownership', 6.8, phase=1.5 + math.pi)
    workplane = Feature.create('Receiving plane', 'datum_plane', {})
    receiver = Feature.create('Linked window section', 'planar_sketch', {'entities': []}, workplane.id)
    graph = FeatureGraph([wall, original, shifted, repair, wrong, workplane, receiver], {'shift': '0 mm'})
    return graph, wall, (shifted, normal), (repair, repair_normal), (wrong, wrong_normal), receiver


def operands(graph, step, normal=None):
    shape = graph.results[step.id]
    faces = shape.faces()
    if normal is None:
        index = next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.CYLINDER)
    else:
        index = max(range(len(faces)), key=lambda i: faces[i].normal_at().dot(normal))
    return step.id, shape, graph.body_names[step.id], index


def project(graph, wall, plate, **options):
    return make_face_pair_intersection(*operands(graph, wall), *operands(graph, *plate),
                                       exact_cylinder_opening_plane=True, **options)


class CylinderOpeningPlaneLinkTest(TestCase):
    def test_moves_retain_stable_names_no_partial_drop_and_recovery_restores_exact_curves(self):
        graph, wall, original, _, _, receiver = fixture()
        link, geometry = project(graph, wall, original)
        self.assertEqual(link['direction_mode'], CYLINDER_OPENING_PLANE_SECTION)
        self.assertEqual(link['section_roles'], ['top-island', 'bottom-around'])
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['ELLIPSE']}] * 2)
        plan = GroupSurfaceRepairPlan(link)
        self.assertEqual(plan.settings, (CYLINDER_OPENING_PLANE_SECTION, None))
        self.assertEqual(plan.face_kinds, ('CYLINDER', 'PLANE'))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertTrue({wall.id, original[0].id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.set_parameters({'shift': '.05 mm'})
        live = graph.results[receiver.id].linked_edges
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertEqual(tuple(name for name, _ in live), tuple(name for name, _ in geometry.edges))
        shifted_roles = project(graph, wall, original)[0]['section_roles']
        self.assertEqual(shifted_roles, link['section_roles'])
        for old, new in zip(geometry.edges, live, strict=True):
            self.assertGreater((old[1].position_at(0.) - new[1].position_at(0.)).length, .03)
        graph.set_parameters({'shift': '-.7 mm'})
        (row,) = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertTrue(row.can_relink)
        assert_same_named_geometry(live, graph.results[receiver.id].linked_edges)
        graph.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(graph, receiver.id))
        assert_same_named_geometry(geometry.edges, graph.results[receiver.id].linked_edges)

    def test_semantic_relink_rejects_opposite_rim_ownership_with_same_curve_types(self):
        graph, wall, original, repair, wrong, receiver = fixture()
        link, _ = project(graph, wall, original)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '-.7 mm'})
        changed, other = project(graph, wall, wrong, link_id=link['id'])
        self.assertEqual(changed['section_topology'], link['section_topology'])
        self.assertEqual(changed['section_roles'], ['bottom-island', 'top-around'])
        with self.assertRaisesRegex(ValueError, 'original round boundary roles'):
            relink_lost_projection(graph, receiver.id, link['id'], changed, other)
        candidate, proof = project(graph, wall, repair, link_id=link['id'])
        relinked = relink_lost_projection(graph, receiver.id, link['id'], candidate, proof)
        self.assertFalse(lost_projections(relinked, receiver.id))
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertEqual(relinked.feature_step(receiver.id).parameters['links'][0]['id'], link['id'])
        assert_same_named_geometry(proof.edges, relinked.results[receiver.id].linked_edges)

    def test_fcad_archive_two_arcs_and_downgrade_refusal(self):
        graph, wall, original, _, _, receiver = fixture()
        link, proof = project(graph, wall, original)
        for invalid in (
            {**link, 'section_roles': list(reversed(link['section_roles']))},
            {**link, 'section_topology': [{'closed': True, 'types': ['ELLIPSE']}, link['section_topology'][1]]},
        ):
            with self.assertRaisesRegex(ValueError, 'two oriented ellipse arcs'):
                validate_surface_projection(invalid)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            filename, prior = (Path(folder) / label for label in ('Island and outside.fcad', 'Prior revision.fcad'))
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), graph.to_data())
            assert_same_named_geometry(proof.edges, loaded.results[receiver.id].linked_edges)
            with ZipFile(filename) as src, ZipFile(prior, 'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], CYLINDER_OPENING_PLANE_ARCHIVE)
                        data = json.dumps({**manifest, 'version': CYLINDER_OPENING_PLANE_ARCHIVE - 1})
                    dst.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(prior, include_feature_graph=True)
