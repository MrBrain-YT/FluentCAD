"""Archive and dependency coverage for explicit trimmed sphere-pair sections."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION
from UI.model.exact_spherical_patch_pair_section import (
    SPHERICAL_PATCH_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    make_face_pair_intersection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_pair_links import selection
from test_exact_sphere_pair_section import latitude
from test_exact_spherical_patch_pair_section import direction


def panel(name, z, azimuth=7., angular_span=166.):
    plane = cad.Plane((0., 0., z), x_dir=direction(azimuth))
    solid = cad.Solid.make_sphere(5., plane, -64., 67., angular_span)
    return Feature.create(name, 'frozen_body', {'brep': encode_body(solid)})


def band(name, low, high):
    plane = cad.Plane((0., 0., 6.), x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))
    solid = cad.Solid.make_sphere(5., plane, latitude(low), latitude(high))
    return Feature.create(name, 'frozen_body', {'brep': encode_body(solid)})


def full(name, height):
    solid = cad.Solid.make_sphere(5., cad.Plane((12., 3., height)))
    return Feature.create(name, 'frozen_body', {'brep': encode_body(solid)})


def design():
    first = panel('Обрезанная сферическая грань', 0.)
    second = band('Полная сферическая полоса', 1., 3.2)
    moving = Feature.create('Смещение второй опоры', 'move',
                            {'translation': [0., 0., 'offset'], 'rotation': [0., 0., 0.]}, second.id)
    replacement = band('Запасная сферическая полоса', 1.4, 3.1)
    periodic_a, periodic_b = full('Первая целая сфера', 0.), full('Вторая целая сфера', 6.)
    plane = Feature.create('Принимающая плоскость', 'datum_plane', {})
    receiver = Feature.create('Пространственные дуги', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([first, second, moving, replacement, periodic_a, periodic_b, plane, receiver],
                         {'offset': '0 mm'})
    return graph, first, moving, replacement, periodic_a, periodic_b, receiver


def major_design():
    first = panel('Широкая сферическая грань А', 0., 0., 240.)
    stock = panel('Широкая сферическая грань Б', 6., 130., 250.)
    moving = Feature.create('Поворот широкой грани', 'move',
                            {'translation': [0., 0., 'offset'], 'rotation': [0., 0., 'roll']}, stock.id)
    plane = Feature.create('Плоскость эскиза', 'datum_plane', {})
    receiver = Feature.create('Две дуги широкого пересечения', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([first, stock, moving, plane, receiver], {'offset': '0 mm', 'roll': '0 deg'})
    return graph, first, moving, receiver


def polar_design():
    frame = cad.Plane((0., 0., 0.), x_dir=(0., 1., 0.), z_dir=(1., 0., 0.))
    cap = cad.Solid.make_sphere(5., frame, latitude(1.5), 90., 65.)
    first = Feature.create('Обрезанная грань с полюсом', 'frozen_body', {'brep': encode_body(cap)})
    body = cad.Solid.make_sphere(5., cad.Plane((0., 0., 6.)))
    stock = Feature.create('Опорная сфера', 'frozen_body', {'brep': encode_body(body)})
    moving = Feature.create('Смещение опорной сферы', 'move',
                            {'translation': ['dx', 0., 'offset'], 'rotation': [0., 0., 0.]}, stock.id)
    plane = Feature.create('Плоскость эскиза', 'datum_plane', {})
    receiver = Feature.create('Дуга от меридиана до широты', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, stock, moving, plane, receiver], {'dx': '0 mm', 'offset': '0 mm'}), first, moving, receiver


def pair(graph, first, second, **options):
    return make_face_pair_intersection(*selection(graph, first), *selection(graph, second), **options)


def exact(graph, first, second, **options):
    return pair(graph, first, second, exact_spherical_patch_pair=True, **options)


def install(graph, receiver, *links):
    graph.edit(receiver.id, parameters={'entities': [], 'links': list(links)})


class ExactSphericalPatchPairLinksTest(TestCase):
    def test_explicit_mode_never_upgrades_generic_or_periodic_pairs(self):
        graph, first, moving, _, periodic_a, periodic_b, _ = design()
        exact_link, geometry = exact(graph, first, moving)
        ordinary, _ = pair(graph, first, moving)
        periodic, _ = pair(graph, periodic_a, periodic_b, exact_sphere_pair=True)
        self.assertEqual(exact_link['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(periodic['direction_mode'], SPHERE_PAIR_SECTION)
        self.assertNotEqual(ordinary['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertFalse(same_surface_projection(ordinary, exact_link))
        self.assertTrue(same_surface_projection(exact_link, exact(graph, moving, first)[0]))
        self.assertTrue(geometry.spatial)
        self.assertEqual(len(geometry.edges), 2)
        with self.assertRaisesRegex(ValueError, 'Choose one exact face section mode'):
            exact(graph, first, moving, exact_sphere_pair=True)
        with self.assertRaisesRegex(ValueError, 'at least one spherical patch'):
            exact(graph, periodic_a, periodic_b)
        for changes in ({SPHERE_PAIR_ANCHOR: 'xyz'}, {'section_roles': ['whole']},
                        {'section_roles': exact_link['section_roles'][:1]},
                        {'section_roles': [exact_link['section_roles'][0]] * 2}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'ordered native boundary'):
                validate_surface_projection({**exact_link, **changes})

    def test_dependents_follow_the_same_directed_arc_then_refuse_lost_geometry(self):
        graph, first, moving, _, _, _, receiver = design()
        link, initial = exact(graph, first, moving)
        install(graph, receiver, link)
        names = tuple(name for name, _ in initial.edges)
        self.assertTrue({first.id, moving.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        pipe = Feature.create('Труба по исходной ветви', 'pipe',
                              {'path': [[receiver.id, 'derived:' + names[0]]], 'size': .12}, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
        for offset in (0.4, -0.5, 0.2):
            with self.subTest(offset=offset):
                graph.set_parameters({'offset': f'{offset} mm'})
                self.assertFalse(lost_projections(graph, receiver.id))
                current = graph.results[receiver.id].linked_edges
                self.assertEqual(tuple(name for name, _ in current), names)
                height = (6. + offset)/2.
                circle_radius = math.sqrt(25.-height*height)
                for (_, edge), role in zip(current, link['section_roles'], strict=True):
                    for fraction, boundary in zip((0., 1.), role.split('>'), strict=True):
                        y = 1. if '-lower-' in boundary else 3.2
                        p = edge.position_at(fraction)
                        self.assertAlmostEqual(p.Y, y, places=9)
                        self.assertAlmostEqual(p.Z, height, places=9)
                        self.assertAlmostEqual(math.hypot(p.X, p.Y), circle_radius, places=9)
                pipe_shape = graph.results[pipe.id]
                self.assertTrue(pipe_shape.is_valid)
                self.assertAlmostEqual(pipe_shape.volume, math.pi*.06**2*current[0][1].length, places=7)
        last = graph.feature_step(receiver.id).parameters['links'][0]['fallback']
        graph.set_parameters({'offset': '13 mm'})
        (lost,) = lost_projections(graph, receiver.id)
        self.assertIn('lost or changed a reviewed boundary branch', lost.issue)
        self.assertIn(pipe.id, graph.blocked)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['fallback'], last)
        graph.set_parameters({'offset': '0 mm'})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertTrue(graph.results[pipe.id].is_valid)

    def test_replacement_needs_explicit_review_of_the_same_anchor_and_roles(self):
        graph, first, moving, alternate, _, _, receiver = design()
        link, _ = exact(graph, first, moving)
        install(graph, receiver, link)
        graph.set_parameters({'offset': '13 mm'})
        with self.assertRaisesRegex(ValueError, 'saved spherical pair anchor'):
            exact(graph, first, alternate, link_id=link['id'])
        witness = {SPHERE_PAIR_ANCHOR: link[SPHERE_PAIR_ANCHOR], 'section_roles': link['section_roles']}
        replacement, geometry = exact(graph, first, alternate, link_id=link['id'], preserve_sphere_pair=witness)
        modified = {**replacement, SPHERE_PAIR_ANCHOR: 'y' if link[SPHERE_PAIR_ANCHOR] != 'y' else 'x'}
        with self.assertRaisesRegex(ValueError, 'saved spherical pair anchor'):
            relink_lost_projection(graph, receiver.id, link['id'], modified, geometry)
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, geometry)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assertTrue(lost_projections(graph, receiver.id))
        (new,) = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual(new['target_face']['feature_id'], alternate.id)
        self.assertEqual({key: new[key] for key in witness}, witness)

    def test_archive_v780_is_required_for_mixed_live_and_lost_links(self):
        graph, first, moving, _, periodic_a, periodic_b, receiver = design()
        link, _ = exact(graph, first, moving)
        periodic, _ = pair(graph, periodic_a, periodic_b, exact_sphere_pair=True)
        install(graph, receiver, link, periodic)
        graph.set_parameters({'offset': '13 mm'})
        with TemporaryDirectory() as folder:
            work = Path(folder)
            snapshot, downgraded = work/'Mixed native sphere pairs.fcad', work/'Not v779.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual(tuple(lost.identifier for lost in lost_projections(opened, receiver.id)), (link['id'],))
            opened.set_parameters({'offset': '-0.4 mm'})
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assertEqual(len(opened.results[receiver.id].linked_edges), 3)
            with ZipFile(snapshot) as src, ZipFile(downgraded, 'w') as dst:
                for member in src.namelist():
                    raw = src.read(member)
                    if member == 'manifest.json':
                        manifest = json.loads(raw)
                        self.assertEqual(manifest['version'], SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE)
                        manifest['version'] -= 1
                        raw = json.dumps(manifest)
                    dst.writestr(member, raw)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(downgraded)


    def test_archive_version_applies_even_if_the_new_recipe_is_only_in_undo_or_redo(self):
        graph, first, moving, _, _, _, receiver = design()
        baseline = graph.to_data()
        link, _ = exact(graph, first, moving)
        install(graph, receiver, link)
        with_link = graph.to_data()
        original = FeatureGraph.from_data(baseline)
        with TemporaryDirectory() as folder:
            for slot in ('undo', 'redo'):
                with self.subTest(slot=slot):
                    path = Path(folder) / f'{slot}.fcad'
                    history = {'undo': [], 'redo': []}
                    history[slot] = [with_link]
                    save_snapshot(path, original.latest_solid, [], [], feature_graph=original, graph_history=history)
                    with ZipFile(path) as package:
                        manifest = json.loads(package.read('manifest.json'))
                    self.assertEqual(manifest['version'], SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE)
                    reopened, recorded = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
                    self.assertEqual(reopened.to_data(), baseline)
                    self.assertEqual(recorded, history)
                    replay = FeatureGraph.from_data(recorded[slot][0])
                    self.assertFalse(lost_projections(replay, receiver.id))
                    self.assertEqual(len(replay.results[receiver.id].linked_edges), 2)

    def test_new_recipe_does_not_bypass_explicit_permission_to_reorient_the_receiver(self):
        graph, first, moving, _, _, _, receiver = design()
        link, _ = exact(graph, first, moving)
        install(graph, receiver, link)
        support = Feature.create('Наклонная плоскость', 'datum_plane', {'normal': [1., 1., 1.]})
        graph = graph.inserting(len(graph.features)-1, [support])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'parallel datum plane'):
            redefine_sketch_plane(graph, receiver.id, support.id)
        self.assertEqual(graph.to_data(), before)


class MajorSphericalPatchPairLinksTest(TestCase):
    """Verify physical endpoints separately from the recipe implementation."""

    def assert_degrees(self, arc, start, stop, height):
        ring_radius = math.sqrt(25. - height*height)
        self.assertEqual(arc.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(arc.is_closed)
        self.assertAlmostEqual(arc.length, ring_radius*math.radians(stop-start), places=9)
        for fraction in (0., .18, .57, .83, 1.):
            theta = math.radians(start + (stop-start)*fraction)
            expected = cad.Vector(ring_radius*math.cos(theta), ring_radius*math.sin(theta), height)
            self.assertLess((arc.position_at(fraction)-expected).length, 2.e-8)

    def test_major_branch_pipe_follows_source_rotations_and_not_the_remaining_branch(self):
        graph, first, moving, receiver = major_design()
        link, preview = exact(graph, first, moving)
        roles = link['section_roles']
        names = tuple(name for name, _ in preview.edges)
        self.assertEqual(len(names), 2)
        primary_role = 'first-meridian-start-rising>second-meridian-end-rising'
        other_role = 'second-meridian-start-rising>first-meridian-end-rising'
        primary = names[roles.index(primary_role)]
        install(graph, receiver, link)
        pipe = Feature.create('Труба по первой короткой дуге', 'pipe',
                              {'path': [[receiver.id, 'derived:'+primary]], 'size': .12}, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
        saved_pipe = graph.feature_step(pipe.id)
        for angle, offset in ((0., 0.), (-4., .4), (7., -.5)):
            with self.subTest(angle=angle, offset=offset):
                graph.set_parameters({'roll': f'{angle} deg', 'offset': f'{offset} mm'})
                live = graph.results[receiver.id].linked_edges
                self.assertEqual(tuple(name for name, _ in live), names)
                self.assertFalse(lost_projections(graph, receiver.id))
                by_role = {role: arc for role, (_, arc) in zip(roles, live, strict=True)}
                self.assert_degrees(by_role[primary_role], 0., 20.+angle, (6.+offset)/2.)
                self.assert_degrees(by_role[other_role], 130.+angle, 240., (6.+offset)/2.)
                self.assertEqual(graph.feature_step(pipe.id), saved_pipe)
                self.assertAlmostEqual(graph.results[pipe.id].volume,
                                       math.pi*.06**2*by_role[primary_role].length, places=8)

        # This source edit leaves the longer arc live in an unrelated fresh
        # review, but it must not become a substitute for the missing short arc.
        fallback = graph.feature_step(receiver.id).parameters['links'][0]['fallback']
        graph.set_parameters({'roll': '-24 deg', 'offset': '0 mm'})
        _, surviving = exact(graph, first, moving)
        self.assertEqual(len(surviving.edges), 1)
        self.assertIn(pipe.id, graph.blocked)
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['fallback'], fallback)
        baseline = graph.to_data()
        with TemporaryDirectory() as directory:
            path = Path(directory)/'Широкое сферическое пересечение.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), baseline)
        self.assertIn(pipe.id, reopened.blocked)
        reopened.set_parameters({'roll': '-4 deg', 'offset': '0 mm'})
        self.assertFalse(lost_projections(reopened, receiver.id))
        self.assertNotIn(pipe.id, reopened.blocked)
        self.assert_degrees(dict(reopened.results[receiver.id].linked_edges)[primary], 0., 16., 3.)


class PolarSphericalPatchPairLinksTest(TestCase):
    def test_live_endpoints_remain_on_the_meridian_and_rim_until_true_pole_contact(self):
        graph, first, moving, receiver = polar_design()
        link, preview = exact(graph, first, moving)
        self.assertEqual(link['section_roles'], ['first-meridian-end-falling>first-lower-falling'])
        ((name, _),) = preview.edges
        install(graph, receiver, link)
        pipe = Feature.create('Труба от меридиана до широты', 'pipe',
                              {'path': [[receiver.id, 'derived:'+name]], 'size': .12}, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
        for update in (0., .4, -.5):
            with self.subTest(update=update):
                graph.set_parameters({'dx': '0 mm', 'offset': f'{update} mm'})
                self.assertFalse(lost_projections(graph, receiver.id))
                ((actual_name, arc),) = graph.results[receiver.id].linked_edges
                self.assertEqual(actual_name, name)
                z = (6. + update)/2.
                radius = math.sqrt(25.-z*z)
                meridian_y = z/math.tan(math.radians(65.))
                self.assertAlmostEqual(arc.position_at(0.).Y, meridian_y, places=9)
                self.assertAlmostEqual(arc.position_at(1.).X, 1.5, places=9)
                stop = math.acos(1.5/radius)
                start = math.asin(meridian_y/radius)
                self.assertAlmostEqual(arc.length, radius*(stop-start), places=9)
                self.assertAlmostEqual(graph.results[pipe.id].volume, math.pi*.06**2*arc.length, places=8)

        last = graph.feature_step(receiver.id).parameters['links'][0]['fallback']
        graph.set_parameters({'dx': '5 mm', 'offset': '-1 mm'})
        (lost,) = lost_projections(graph, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertIn('lost or changed a reviewed boundary branch', lost.issue)
        self.assertIn(pipe.id, graph.blocked)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['fallback'], last)
        with TemporaryDirectory() as folder:
            file = Path(folder)/'Обрезанная грань и полюс.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],
                                 SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE)
        self.assertEqual(reopened.to_data(), graph.to_data())
        self.assertIn(pipe.id, reopened.blocked)
        reopened.set_parameters({'dx': '0 mm', 'offset': '.4 mm'})
        self.assertFalse(lost_projections(reopened, receiver.id))
        self.assertNotIn(pipe.id, reopened.blocked)
        self.assertEqual(reopened.results[receiver.id].linked_edges[0][0], name)
