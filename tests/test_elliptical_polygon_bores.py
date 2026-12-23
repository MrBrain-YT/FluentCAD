"""Named elliptic Loft bores retain distinct complete native inner shells."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_elliptical_polygon_loft import (
    ELLIPTICAL_POLYGON_BORE_ARCHIVE, ELLIPTICAL_POLYGON_RING,
    EllipticalRingChart, closed_elliptical_polygon_loft,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.loft_rims import section_rims
from UI.model.snapshot import load_snapshot, save_snapshot
from test_closed_polygon_bore_recovered import eccentric_volume
from test_closed_polygon_multibore_recovered import fixture as circular_bores
from test_closed_polygon_ring_recovered import expected
from test_elliptical_polygon_correspondence import PLANE, RADII
from test_parallel_sweep_native import volume
from test_planar_patch_surface import _brep
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def elliptical_sections(angles, offsets, sizes, reversed_order=()):
    chart = EllipticalRingChart.from_radii(PLANE, *RADII)
    circular, _ = circular_bores(angles, offsets, sizes, swapped=reversed_order)
    faces, order, centers = [], [], []
    for i, face in enumerate(circular):
        def mapped(wire):
            return cad.Wire.make_polygon(
                [chart.world(edge.position_at(0.)) for edge in wire.order_edges()], close=True)

        world_face = cad.Face(mapped(face.outer_wire()), [mapped(wire) for wire in face.inner_wires()])
        faces.append(world_face)
        angle = angles[i]
        radial = cad.Vector(math.cos(angle), math.sin(angle), 0.)
        points = [chart.world(radial * (chart.radius + row[i][0]) + cad.Vector(0, 0, row[i][1]))
                  for row in offsets]
        centers.append(points)
        actual = tuple(cad.Face(wire).center(cad.CenterOf.MASS) for wire in world_face.inner_wires())
        order.append(tuple(next(j for j, p in enumerate(actual) if (p - center).length < 1.e-7)
                           for center in points))
    return chart, faces, order, centers


def feature_recipe(hole_count=2):
    datum = Feature.create('Elliptic frame', 'datum_plane', {
        'origin': list(PLANE.origin), 'normal': list(PLANE.z_dir), 'x_dir': list(PLANE.x_dir)})
    chart = EllipticalRingChart.from_radii(PLANE, *RADII)
    steps, sketches, rays = [datum], [], []
    for index in range(4):
        theta = math.pi * index / 2.
        radial = cad.Vector(math.cos(theta), math.sin(theta), 0.)
        center = chart.world(radial * chart.radius)
        ray = (center - PLANE.origin).normalized()
        scale = (center - PLANE.origin).length / chart.radius
        rays.append(ray)
        frame = Feature.create(f'Station {index + 1}', 'datum_plane', {
            'origin': list(center), 'normal': list(PLANE.z_dir.cross(ray)), 'x_dir': list(ray)})
        points = {'a': [-3., -1.6], 'b': [3., -1.6], 'c': [3., 1.6], 'd': [-3., 1.6]}
        loops = ['abcda']
        for k, labels in enumerate(('efgh', 'ijkl')[:hole_count]):
            x = (-1.3, 1.3)[k] + .1 * index
            y = .2 * (-1.)**k
            points.update(dict(zip(labels, ([x + u, y + v] for u, v in
                                            ((-.3,-.25),(.3,-.25),(.3,.25),(-.3,.25))), strict=True)))
            loops.append(labels + labels[0])
        transformed = {label: [x * scale, -y] for label, (x, y) in points.items()}
        sketch = Feature.create(f'Bores {index + 1}', 'planar_sketch', {
            'points': transformed, 'entities': [{'type': 'line', 'points': list(loop)} for loop in loops]}, frame.id)
        steps.extend((frame, sketch))
        sketches.append(sketch)
    graph = FeatureGraph(steps)
    sections, names = [], []
    for sketch, ray in zip(sketches, rays, strict=True):
        result = graph.results[sketch.id]
        profile = next(i for i, face in enumerate(result.profiles) if len(face.inner_wires()) == hole_count)
        sections.append({'sketch_id': sketch.id, 'profile_index': profile})
        named = section_rims(result, result.profiles[profile])[1:]
        names.append(tuple(key for key, _ in sorted(named, key=lambda row: row[1].center().dot(ray))))
    links = [[index, left, right]
             for index, (first, last) in enumerate(zip(names, (*names[1:], names[0]), strict=True))
             for left, right in zip(first, last, strict=True)]
    loft = Feature.create('Moving elliptical bores', 'loft', {
        'closed': True, 'sections': sections, 'hole_matches': links,
        ELLIPTICAL_POLYGON_RING: {'plane': datum.id, 'x_radius': RADII[0], 'y_radius': RADII[1],
                                  'moving_bores': True}})
    return graph, loft, datum


class EllipticalBoreGeometryTest(unittest.TestCase):
    def test_two_independent_eccentric_paths_preserve_native_voids_and_first_moment(self):
        angles = (0., 1.4, 2.9, 4.4, 5.6)
        a = ((-1.4,.15),(-1.85,.32),(-1.2,.51),(-1.68,.22),(-1.42,.14))
        b = ((1.3,-.24),(1.6,-.33),(1.75,-.53),(1.35,-.32),(1.3,-.21))
        aa = ((.25,.25),(.22,.37),(.29,.35),(.22,.31),(.26,.26))
        bb = ((.31,.24),(.29,.31),(.28,.39),(.26,.31),(.24,.25))
        chart, faces, mapping, centers = elliptical_sections(angles, (a,b), (aa,bb), reversed_order=(1,3))
        self.assertNotEqual(mapping[0], mapping[1])
        original = tuple(map(_brep, faces))
        gaps = tuple(y-x for x,y in zip(angles, (*angles[1:],math.tau), strict=True))
        wanted = chart.determinant * (expected(((1.85,1.4),)*5,gaps)
                                     - eccentric_volume(aa,a,gaps)-eccentric_volume(bb,b,gaps))
        for rows, links in ((faces,mapping),(faces[::-1],mapping[::-1])):
            native = closed_elliptical_polygon_loft(rows, chart, bore_map=links)
            self.assertTrue(native.is_valid)
            self.assertEqual(len(native.shells()),3)
            self.assertAlmostEqual(volume(native),wanted,delta=6.e-5)
            for i, theta in enumerate(angles):
                station = chart.world(cad.Vector(chart.radius * math.cos(theta),
                                                 chart.radius * math.sin(theta), 0.))
                self.assertTrue(native.is_inside(station))
                for center in centers[i]:
                    self.assertFalse(native.is_inside(center))
                for wire in faces[i].inner_wires():
                    point = cad.Vertex(*wire.edges()[0].position_at(.37))
                    self.assertLess(min(skin.distance_to(point) for skin in native.faces()), 1.e-6)
        self.assertEqual(tuple(map(_brep, faces)), original)

    def test_full_path_certificate_rejects_relabelled_adjacent_holes_and_bad_map(self):
        angles = tuple(i*math.pi/2. for i in range(4))
        a,b = ((-1.3,0.),)*4, ((1.3,0.),)*4
        size = ((.28,.27),)*4
        chart, faces, mapping, _ = elliptical_sections(angles,(a,b),(size,size))
        self.assertTrue(all(face.is_valid for face in faces))
        inverted = list(mapping)
        inverted[1] = mapping[1][::-1]
        with self.assertRaisesRegex(ValueError,'touch or cross'):
            closed_elliptical_polygon_loft(faces, chart, bore_map=inverted)
        inverted[1] = (1,1)
        with self.assertRaisesRegex(ValueError,'bijective'):
            closed_elliptical_polygon_loft(faces, chart, bore_map=inverted)
        with self.assertRaisesRegex(ValueError,'same reviewed bore count'):
            closed_elliptical_polygon_loft(faces, chart, bore_map=[(0,)]*4)

    def test_four_independent_voids_remain_separate_shells_and_material_is_not_lost(self):
        angles = tuple(i * math.pi / 2. for i in range(4))
        offsets = tuple((center,) * 4 for center in ((-2.,-.8),(-2.,.8),(2.,-.8),(2.,.8)))
        sizes = tuple(((.18,.19),) * 4 for _ in offsets)
        chart, faces, mapping, centers = elliptical_sections(angles, offsets, sizes)
        native = closed_elliptical_polygon_loft(faces, chart, bore_map=mapping)
        self.assertTrue(native.is_valid)
        self.assertEqual(len(native.shells()),5)
        for points, theta in zip(centers, angles, strict=True):
            self.assertTrue(all(not native.is_inside(center) for center in points))
            delta = cad.Vector(chart.radius * math.cos(theta), chart.radius * math.sin(theta), 0.)
            self.assertTrue(native.is_inside(chart.world(delta)))


class EllipticalBoreHistoryTest(unittest.TestCase):
    def test_one_eccentric_bore_with_named_cycle_saves_and_reconstructs(self):
        graph, loft, _ = feature_recipe(1)
        accepted = graph.inserting(len(graph.features), [loft])
        self.assertEqual(len(accepted.latest_solid.shells()), 2)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'eccentric-ellipse.fcad')
            save_snapshot(file, accepted.latest_solid, [], [], feature_graph=accepted)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(loft.id), loft)
            self.assertAlmostEqual(volume(loaded.latest_solid), volume(accepted.latest_solid), delta=1.e-7)
            with ZipFile(file) as original:
                files = {name: original.read(name) for name in original.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], ELLIPTICAL_POLYGON_BORE_ARCHIVE)
            meta['version'] = 532
            files['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as archive:
                for name, content in files.items():
                    archive.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'bore archive'):
                load_snapshot(file)

    def test_incomplete_nonidentity_and_crossing_closed_links_do_not_rebuild(self):
        graph, loft, _ = feature_recipe()
        good = loft.parameters['hole_matches']
        built = graph.inserting(len(graph.features), [loft])
        nonidentity = [row[:] for row in good]
        nonidentity[-1][2], nonidentity[-2][2] = nonidentity[-2][2], nonidentity[-1][2]
        crossed = [row[:] for row in nonidentity]
        crossed[0][2], crossed[1][2] = crossed[1][2], crossed[0][2]
        for refs, why in (([], 'including the closing seam'),
                          (good[:-2], 'including the closing seam'),
                          (nonidentity, 'reconnect each named bore'), (crossed, 'touch or cross')):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                built.replacing(replace(loft, parameters={**loft.parameters, 'hole_matches': refs}))
        self.assertEqual(built.feature_step(loft.id), loft)


class EllipticalBoreViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_viewport_click_authors_each_named_pair_including_closing_seam(self):
        graph, loft, datum = feature_recipe(1)
        manager = self.fixture(graph)
        keys = [(row['sketch_id'], row['profile_index']) for row in loft.parameters['sections']]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(keys, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.closed.setChecked(True)
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('elliptical_bores'))
        dialog.ellipse_datum.setCurrentIndex(dialog.ellipse_datum.findData(datum.id))
        self.assertTrue(dialog.ellipse_radius_inputs['x_radius'].apply_input('13 mm'))
        self.assertTrue(dialog.ellipse_radius_inputs['y_radius'].apply_input('7 mm'))
        self.assertIn('including the closing seam', dialog.message.text())
        dialog.match_holes.setChecked(True)
        for level, left, right in loft.parameters['hole_matches']:
            dialog.match_interval.setCurrentIndex(level)
            for side, key in enumerate((left, right)):
                actor = next(actor for actor, location in dialog.hole_actors.items()
                             if location == (side, key))
                # Supply the selected drawn actor at the picking boundary.
                picker = SimpleNamespace(GetActor=lambda: actor)
                with patch.object(manager, '_pick_actor', return_value=picker) as pick:
                    dialog._pick_hole()
                self.assertIn(actor, pick.call_args.args[0])
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        actual = dialog.candidate.features[-1]
        self.assertEqual(actual.parameters['hole_matches'], loft.parameters['hole_matches'])
        candidate = dialog.candidate
        dialog.reject()
        manager.install_parametric_graph(candidate, record=True)
        edit = LoftDialog(manager, feature_id=actual.id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertEqual(edit.ring_sections.currentData(), 'elliptical_bores')
        self.assertIn('4 → 1', edit.match_interval.itemText(3))
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
