"""Directed sphere-pair intersection links and exact archive replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_sphere_pair_section import (
    SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION, SPHERE_PAIR_SECTION_ARCHIVE,
    exact_sphere_pair_section, sphere_pair_role,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    FACE_PAIR_GROUP, make_face_pair_intersection, rebuild_surface_projection, same_surface_projection,
    validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_pair_section import latitude


def stock(name, origin, axis, x_dir, band=None):
    if band is not None:
        angles = tuple(latitude(height) for height in band)
    else:
        angles = (-90., 90.)
    solid = cad.Solid.make_sphere(5., cad.Plane(origin, x_dir=x_dir, z_dir=axis), *angles)
    return Feature.create(name, 'frozen_body', {'brep': encode_body(solid)})


def design():
    first = stock('Первая сферическая полоса', (0., 0., 0.), (1., 0., 0.), (0., 1., 0.), (-2.8, 2.8))
    base = stock('Вторая сферическая полоса', (0., 0., 6.), (0., 1., 0.), (1., 0., 0.), (-3.9, 3.9))
    second = Feature.create('Поворот второй полосы', 'move',
                            {'rotation': [0., 0., 'roll'], 'translation': [0., 0., 'offset']}, base.id)
    replacement = stock('Отдельная запасная полоса', (0., 0., 6.), (0., 1., 0.), (1., 0., 0.), (-3.85, 3.85))
    whole_a = stock('Целая сфера А', (22., 3., 1.), (0., 0., 1.), (1., 0., 0.))
    whole_b = stock('Целая сфера Б', (22., 3., 7.), (0., 0., 1.), (1., 0., 0.))
    plane = Feature.create('Плоскость эскиза', 'datum_plane', {})
    sketch = Feature.create('Пространственное пересечение', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([first, base, second, replacement, whole_a, whole_b, plane, sketch],
                         {'roll': '0 deg', 'offset': '0 mm'})
    return graph, first, second, replacement, whole_a, whole_b, sketch


def selection(graph, step):
    shape = graph.results[step.id]
    index, = [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.SPHERE]
    return step.id, shape, graph.body_names[step.id], index


def build(graph, first, second, **settings):
    return make_face_pair_intersection(*selection(graph, first), *selection(graph, second), **settings)


def exact(graph, first, second, **settings):
    return build(graph, first, second, exact_sphere_pair=True, **settings)


def face(graph, step):
    _, shape, _, index = selection(graph, step)
    return shape.faces()[index]


def ordered(graph, first, second, link):
    return rebuild_surface_projection(link, graph.results[first.id], graph.results[second.id],
                                      graph.body_names[second.id], source_names=graph.body_names[first.id])


class SpherePairLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_explicit_mode_does_not_change_default_and_refuses_unrelated_or_malformed_fields(self):
        graph, first, second, _, whole_a, whole_b, _ = design()
        ordinary, _ = build(graph, whole_a, whole_b)
        linked, whole = exact(graph, whole_a, whole_b)
        self.assertEqual(ordinary['direction_mode'], FACE_PAIR_GROUP)
        self.assertNotIn(SPHERE_PAIR_ANCHOR, ordinary)
        self.assertFalse(same_surface_projection(ordinary, linked))
        self.assertEqual(linked['section_roles'], ['whole'])
        self.assertTrue(whole.edges[0][1].is_closed)
        self.assertTrue(same_surface_projection(linked, exact(graph, whole_b, whole_a)[0]))
        with self.assertRaisesRegex(ValueError, 'Only an exact spherical pair'):
            validate_surface_projection({**ordinary, SPHERE_PAIR_ANCHOR: linked[SPHERE_PAIR_ANCHOR]})
        with self.assertRaisesRegex(ValueError, 'Choose one exact face section mode'):
            exact(graph, first, second, exact_sphere_plane=True)
        arc, _ = exact(graph, first, second)
        entry, exit = arc['section_roles'][0].split('>')
        stem, direction = entry.rsplit('-', 1)
        wrong_entry = stem + ('-falling' if direction == 'rising' else '-rising')
        for changes in ({SPHERE_PAIR_ANCHOR: 'xy'},
                        {'section_roles': arc['section_roles'][::-1]+[arc['section_roles'][0]]},
                        {'section_roles': [arc['section_roles'][0]]*4},
                        {'section_roles': [arc['section_roles'][0][::-1], *arc['section_roles'][1:]]},
                        {'section_roles': ['whole']},
                        {'section_roles': [f'{wrong_entry}>{exit}',
                                           *arc['section_roles'][1:]]}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'ordered latitude branch identities'):
                validate_surface_projection({**arc, **changes})

    def test_angular_order_changes_but_saved_directed_names_and_pipe_keep_original_branch(self):
        graph, a, b, _, _, _, sketch = design()
        link, fresh = exact(graph, a, b)
        self.assertEqual(link['direction_mode'], SPHERE_PAIR_SECTION)
        self.assertEqual(len(fresh.edges), 4)
        roles = link['section_roles']
        names = tuple(name for name, _ in fresh.edges)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        self.assertTrue({a.id, b.id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
        tube = Feature.create('Трубка по одной исходной дуге', 'pipe', {'path': [[sketch.id, 'derived:'+names[0]]],
                                                                   'size': .12}, sketch.id)
        graph = graph.inserting(len(graph.features), [tube])
        for angle in (18., -17., 4.):
            with self.subTest(angle=angle):
                graph.set_parameters({'roll': f'{angle} deg', 'offset': '0 mm'})
                self.assertFalse(lost_projections(graph, sketch.id))
                _, pieces = exact_sphere_pair_section(face(graph, a), face(graph, b), direction_axis=link[SPHERE_PAIR_ANCHOR])
                oracle = {sphere_pair_role(part): part.edge for part in pieces}
                if angle == -17.:
                    self.assertNotEqual(list(oracle), roles)
                result = ordered(graph, a, b, link)
                self.assertEqual(tuple(name for name, _ in result.edges), names)
                for role, (_, edge) in zip(roles, result.edges, strict=True):
                    for station in (0., .29, .75, 1.):
                        self.assert_point(edge.position_at(station), oracle[role].position_at(station))
                pipe = graph.results[tube.id]
                self.assertTrue(pipe.is_valid)
                self.assertAlmostEqual(pipe.volume, math.pi*.06**2*oracle[roles[0]].length, places=7)
        last = dict(graph.results[sketch.id].linked_edges)[names[0]].position_at(.5)
        graph.set_parameters({'roll': '40 deg', 'offset': '0 mm'})
        lost, = lost_projections(graph, sketch.id)
        self.assertIn('lost or changed a reviewed latitude branch', lost.issue)
        self.assertIn(tube.id, graph.blocked)
        self.assert_point(dict(graph.results[sketch.id].linked_edges)[names[0]].position_at(.5), last)
        graph.set_parameters({'roll': '-17 deg', 'offset': '0 mm'})
        self.assertFalse(lost_projections(graph, sketch.id))
        self.assertTrue(graph.results[tube.id].is_valid)


    def test_lost_section_keeps_original_cache_and_explicit_repair_cannot_change_recipe(self):
        graph, a, b, alternate, _, _, sketch = design()
        link, _ = exact(graph, a, b)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        fallback = graph.feature_step(sketch.id).parameters['links'][0]['fallback']
        graph.set_parameters({'roll': '0 deg', 'offset': '13 mm'})
        lost, = lost_projections(graph, sketch.id)
        self.assertIn('cross away from tangency', lost.issue)
        self.assertTrue(lost.can_group_relink)
        self.assertEqual(graph.feature_step(sketch.id).parameters['links'][0]['fallback'], fallback)
        with self.assertRaisesRegex(ValueError, 'saved spherical pair anchor'):
            exact(graph, a, alternate, link_id=link['id'])
        retained = {SPHERE_PAIR_ANCHOR: link[SPHERE_PAIR_ANCHOR], 'section_roles': link['section_roles']}
        replacement, preview = exact(graph, a, alternate, link_id=link['id'], preserve_sphere_pair=retained)
        wrong = {**replacement, SPHERE_PAIR_ANCHOR: 'z'}
        with self.assertRaisesRegex(ValueError, 'saved spherical pair anchor'):
            relink_lost_projection(graph, sketch.id, link['id'], wrong, preview)
        fixed = relink_lost_projection(graph, sketch.id, link['id'], replacement, preview)
        self.assertFalse(lost_projections(fixed, sketch.id))
        current, = fixed.feature_step(sketch.id).parameters['links']
        self.assertEqual({key: current[key] for key in retained}, retained)
        self.assertEqual(current['target_face']['feature_id'], alternate.id)
        self.assertTrue(lost_projections(graph, sketch.id))

    def test_v779_reopens_live_and_cached_mixed_circle_geometry_and_rejects_downgrade(self):
        graph, a, b, _, whole_a, whole_b, sketch = design()
        bounded, _ = exact(graph, a, b)
        whole, _ = exact(graph, whole_a, whole_b)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [bounded, whole]})
        graph.set_parameters({'roll': '0 deg', 'offset': '13 mm'})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Exact sphere sections.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            lost, = lost_projections(opened, sketch.id)
            self.assertEqual(lost.identifier, bounded['id'])
            opened.set_parameters({'roll': '18 deg', 'offset': '0 mm'})
            self.assertFalse(lost_projections(opened, sketch.id))
            self.assertEqual(len(ordered(opened, a, b, bounded).edges), 4)
            self.assertTrue(ordered(opened, whole_a, whole_b, whole).edges[0][1].is_closed)
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    content = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(content)
                        self.assertEqual(manifest['version'], SPHERE_PAIR_SECTION_ARCHIVE)
                        manifest['version'] -= 1
                        content = json.dumps(manifest)
                    writer.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)
