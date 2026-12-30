"""The existing piecewise cylinder path gets immutable original axial rim owners."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.cylinder_axial_projection_link import (
    AXIAL_RIMS_LOST, CYLINDER_AXIAL_RIM_ARCHIVE, CYLINDER_AXIAL_RIM_WITNESS, resolve_axial_rim_review,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.native_section_owner_references import donor_index
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_lines,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_piecewise_cylinder_closest import PIECEWISE_CYLINDER_ARCHIVE, PIECEWISE_CYLINDER_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot


def design(angle=360., high=11.):
    target = cad.Solid.make_cylinder(5., 8., angle=angle)
    stock = Feature.create('Цилиндр с двумя торцами', 'frozen_body', {'brep': encode_body(target)})
    begin, end = cad.Vector(9., 2., -2.), cad.Vector(3., 9., high)
    direction = (end - begin).normalized()
    normal = direction.cross(cad.Vector(0., 0., 1.)).normalized()
    frame = Feature.create('Исходная наклонная плоскость', 'datum_plane',
                           {'origin': list(begin), 'normal': list(normal), 'x_dir': list(direction)})
    source = Feature.create('Исходный отрезок', 'planar_sketch',
                            {'points': {'a': [0., 0.], 'b': ['reach', 0.]},
                             'entities': [{'type': 'line', 'points': ['a', 'b']}]}, frame.id)
    receiver_plane = Feature.create('Плоскость приёмника', 'datum_plane', {})
    receiver = Feature.create('Проекция с торцами', 'planar_sketch', {'entities': []}, receiver_plane.id)
    length = (end - begin).length
    graph = FeatureGraph([stock, frame, source, receiver_plane, receiver], {'reach': length})
    shape = graph.results[stock.id]
    index, = [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER]
    key, _ = named_surface_projection_lines(graph.results[source.id])[0]
    link, geometry = make_surface_projection(source.id, graph.results[source.id], key, stock.id, shape, index,
                                             graph.body_names[stock.id], closest=True)
    graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
    return graph, stock, source, receiver, length, link, geometry


class CylinderAxialProjectionLinkTest(TestCase):
    def assert_rim(self, graph, stock, reference, height):
        target = graph.results[stock.id]
        idx = donor_index(reference, target, graph.body_names[stock.id])
        edge = target.edges()[idx]
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        for t in (0., .39, .87, 1.):
            self.assertAlmostEqual(edge.position_at(t).Z, height, places=7)

    def test_existing_mode_pins_full_or_sector_rims_and_one_or_two_donors(self):
        for angle, high, roles in (
            (360., 11., ['inside-bottom', 'inside-middle', 'inside-top']),
            (120., 11., ['inside-bottom', 'inside-middle', 'inside-top']),
            (120., 6., ['inside-bottom', 'inside-middle']),
        ):
            with self.subTest(angle=angle, high=high):
                graph, stock, _, _, _, link, geometry = design(angle, high)
                self.assertEqual(link['direction_mode'], PIECEWISE_CYLINDER_CLOSEST)
                self.assertEqual(link['section_roles'], roles)
                donors = link[CYLINDER_AXIAL_RIM_WITNESS]['donors']
                self.assertEqual(set(donors), {'rim-lower', 'rim-upper'} if high > 8. else {'rim-lower'})
                for key, donor in donors.items():
                    self.assertEqual(donor['body_id'], link['target_face']['body_id'])
                    self.assertFalse(donor['track_survivors'])
                    self.assert_rim(graph, stock, donor, 0. if key == 'rim-lower' else 8.)
                keys = [key for key, _ in geometry.edges]
                self.assertEqual(keys, [f"{link['id']}:section:1:{i}" for i in range(1, len(roles)+1)])

    def test_review_resolves_original_native_rims_in_requested_order_and_refuses_substitution(self):
        graph, stock, _, _, _, link, _ = design(120.)
        target = graph.results[stock.id]
        path_order = ('rim-upper', 'rim-lower')
        found = resolve_axial_rim_review(graph, link, path_order)
        self.assertEqual(tuple(role for role, _ in found), path_order)
        saved = link[CYLINDER_AXIAL_RIM_WITNESS]['donors']
        for role, edge in found:
            self.assertTrue(edge.is_same(target.edges()[donor_index(saved[role], target, graph.body_names[stock.id])]))
        altered = deepcopy(link)
        altered[CYLINDER_AXIAL_RIM_WITNESS]['donors']['rim-upper'] = saved['rim-lower']
        with self.assertRaisesRegex(ValueError, AXIAL_RIMS_LOST):
            resolve_axial_rim_review(graph, altered, ('rim-lower',))

    def test_archive_version_gates_pinning_without_changing_legacy_recipe(self):
        graph, _, _, receiver, _, pinned, _ = design()
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Границы проекции.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(snapshot) as zipped:
                data = {filename: zipped.read(filename) for filename in zipped.namelist()}
            meta = json.loads(data['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_AXIAL_RIM_ARCHIVE)
            downgraded = Path(work) / 'Старый заголовок.fcad'
            data['manifest.json'] = json.dumps({**meta, 'version': PIECEWISE_CYLINDER_ARCHIVE})
            with ZipFile(downgraded, 'w') as archive:
                for name, value in data.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(downgraded, include_feature_graph=True)
            older = {key: value for key, value in pinned.items() if key != CYLINDER_AXIAL_RIM_WITNESS}
            graph.edit(receiver.id, parameters={'entities': [], 'links': [older]})
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(snapshot) as zipped:
                info = json.loads(zipped.read('manifest.json'))
            self.assertEqual(info['version'], PIECEWISE_CYLINDER_ARCHIVE)
            self.assertFalse(lost_projections(load_snapshot(snapshot, include_feature_graph=True)[-1], receiver.id))

    def test_valid_but_opposite_rim_is_not_an_allowed_donor_substitution(self):
        graph, stock, source, _, _, pinned, _ = design()
        altered = deepcopy(pinned)
        donors = altered[CYLINDER_AXIAL_RIM_WITNESS]['donors']
        donors['rim-lower'], donors['rim-upper'] = donors['rim-upper'], donors['rim-lower']
        validate_surface_projection(altered)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, AXIAL_RIMS_LOST):
            rebuild_surface_projection(altered, graph.results[source.id], graph.results[stock.id],
                                       graph.body_names[stock.id])
        for bad in ({**altered, 'direction_mode': 'closest_spatial_cylinder'},
                    {**altered, CYLINDER_AXIAL_RIM_WITNESS: {'donors': {'rim-upper': donors['rim-upper']}}}):
            with self.assertRaises(ValueError):
                validate_surface_projection(bad)

    def test_source_can_move_with_same_rims_but_lost_role_blocks_until_restored(self):
        graph, _, _, receiver, length, pinned, path = design(120.)
        keys = tuple(key for key, _ in path.edges)
        graph.set_parameters({'reach': length * .96})
        self.assertEqual(tuple(key for key, _ in graph.results[receiver.id].linked_edges), keys)
        self.assertFalse(lost_projections(graph, receiver.id))
        graph.set_parameters({'reach': length * .62})
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, pinned['id'])
        self.assertFalse(row.can_relink)
        self.assertEqual(set(graph.results[receiver.id].unresolved_section_curves), set(keys))
        graph.set_parameters({'reach': length})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertEqual(tuple(key for key, _ in graph.results[receiver.id].linked_edges), keys)
