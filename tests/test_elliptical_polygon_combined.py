"""One exact periodic Loft can use variable outer rims and moving inner rims."""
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
    ELLIPTICAL_POLYGON_COMBINED_ARCHIVE, ELLIPTICAL_POLYGON_RING,
    EllipticalRingChart, closed_elliptical_polygon_loft,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.loft_corner_mapping import corner_options, resolve_corner
from UI.model.loft_rims import section_rims
from UI.model.snapshot import load_snapshot, save_snapshot
from test_closed_polygon_bore_recovered import eccentric_volume
from test_closed_polygon_corners_recovered import OUTLINES, independent_volume, sections_for_outlines
from test_closed_polygon_ring_recovered import BASE
from test_elliptical_polygon_correspondence import PLANE, RADII, MIXED, common_perimeter, recipe as simple_recipe
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


CENTERS = (((-.36,-.18),(-.32,-.13),(-.31,-.17),(-.29,-.19)),
           ((.42,.15),(.39,.17),(.45,.19),(.41,.21)))
SCALES = (((.06,.08),(.07,.08),(.06,.09),(.07,.08)),
          ((.07,.08),(.07,.09),(.08,.08),(.07,.08)))
GAPS = (math.pi / 2.,) * 4


def authored_rows(outlines, offsets=CENTERS, scales=SCALES):
    _, _, outer = sections_for_outlines(outlines)
    openings = []
    for track_offsets, track_scales in zip(offsets, scales, strict=True):
        openings.append(tuple(tuple((x + a * u, y + b * v) for u, v in BASE)
                              for (x,y), (a,b) in zip(track_offsets, track_scales, strict=True)))
    return outer, openings


def face_geometry(outlines, offsets=CENTERS, scales=SCALES):
    chart = EllipticalRingChart.from_radii(PLANE, *RADII)
    outer, openings = authored_rows(outlines, offsets, scales)
    faces, anchors, maps = [], [], []
    for i, points in enumerate(outer):
        theta = i * math.pi / 2.
        ray = cad.Vector(math.cos(theta), math.sin(theta), 0.)

        def world(x, y):
            return chart.world(ray * (chart.radius + x) + cad.Vector(0,0,y))

        def wire(row):
            return cad.Wire.make_polygon([world(x,y) for x,y in row], close=True)

        hole_rims = [wire(track[i]) for track in openings]
        face = cad.Face(wire(points), hole_rims[::-1] if i % 2 else hole_rims)
        faces.append(face)
        anchors.append(world(*points[0]))
        expected_centers = [world(*row[i]) for row in offsets]
        native_centers = [cad.Face(rim).center(cad.CenterOf.MASS) for rim in face.inner_wires()]
        maps.append(tuple(next(k for k, point in enumerate(native_centers) if (point - center).length < 1.e-7)
                          for center in expected_centers))
    return chart, faces, anchors, maps


def graph_recipe(outlines=MIXED, correspondence='resample'):
    chart = EllipticalRingChart.from_radii(PLANE, *RADII)
    exterior, openings = authored_rows(outlines)
    datum = Feature.create('Ellipse datum', 'datum_plane', {
        'origin': list(PLANE.origin), 'normal': list(PLANE.z_dir), 'x_dir': list(PLANE.x_dir)})
    steps, sketches, rays = [datum], [], []
    for i, points in enumerate(exterior):
        azimuth = i * math.pi / 2.
        canonical = cad.Vector(math.cos(azimuth), math.sin(azimuth), 0.) * chart.radius
        center = chart.world(canonical)
        ray = (center - PLANE.origin).normalized()
        scale = (center - PLANE.origin).length / chart.radius
        frame = Feature.create(f'Station {i+1}', 'datum_plane', {
            'origin': list(center), 'x_dir': list(ray), 'normal': list(PLANE.z_dir.cross(ray))})
        labels = [tuple(f'outer{j}' for j in range(len(points))), ('a','b','c','d'), ('e','f','g','h')]
        coordinates = [points, *(track[i] for track in openings)]
        sketch = Feature.create(f'Section {i+1}', 'planar_sketch', {
            'points': {name: [x * scale,-y] for names, row in zip(labels, coordinates, strict=True)
                       for name, (x,y) in zip(names, row, strict=True)},
            'entities': [{'type': 'line', 'points': [*names,names[0]]} for names in labels]}, frame.id)
        steps.extend((frame, sketch))
        sketches.append(sketch)
        rays.append(ray)
    graph = FeatureGraph(steps)
    sections, names, corners = [], [], []
    for sketch, ray in zip(sketches, rays, strict=True):
        feature = graph.results[sketch.id]
        index = next(j for j, face in enumerate(feature.profiles) if len(face.inner_wires()) == 2)
        sections.append({'sketch_id': sketch.id, 'profile_index': index})
        rims = section_rims(feature, feature.profiles[index])[1:]
        names.append(tuple(key for key, _ in sorted(rims, key=lambda row: row[1].center().dot(ray))))
        corners.append({'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 'outer0'})
    pairs = zip(names, (*names[1:],names[0]), strict=True)
    links = [[i, left, right] for i, (a,b) in enumerate(pairs) for left,right in zip(a,b,strict=True)]
    loft = Feature.create('Variable hollow ring', 'loft', {
        'closed': True, 'sections': sections, 'hole_matches': links, 'loft_corner_refs': corners,
        ELLIPTICAL_POLYGON_RING: {'plane':datum.id, 'x_radius':RADII[0], 'y_radius':RADII[1],
                                  'correspondence':correspondence, 'moving_bores':True}})
    return graph, loft, datum


class HollowEllipseGeometryTest(unittest.TestCase):
    def test_exact_independent_volume_and_every_authored_outer_and_inner_side(self):
        for outlines, mode in ((MIXED,'resample'),(OUTLINES,'corners')):
            chart, rows, anchors, mapping = face_geometry(outlines)
            outer, _ = authored_rows(outlines)
            tracks = common_perimeter(outer) if mode=='resample' else outer
            wanted = chart.determinant * (independent_volume(tracks) - sum(
                eccentric_volume(sizes, offsets, GAPS) for sizes, offsets in zip(SCALES,CENTERS,strict=True)))
            with self.subTest(mode=mode):
                result = closed_elliptical_polygon_loft(rows, chart, correspondence=mode,
                                                        corners=anchors, bore_map=mapping)
                self.assertEqual(len(result.shells()),3)
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(volume(result),wanted,delta=4.e-5)
                for section in rows:
                    for rim in (section.outer_wire(), *section.inner_wires()):
                        for edge in rim.edges():
                            for t in (0., .36, 1.):
                                point = cad.Vertex(*edge.position_at(t))
                                self.assertLess(min(skin.distance_to(point) for skin in result.faces()), 1.e-6)

    def test_rotating_section_tracks_refuse_an_intermediate_wall_breach(self):
        wide = ((-4.,-1.),(4.,-1.),(4.,1.),(-4.,1.))
        tall = tuple((-y,x) for x,y in wide)
        outlines = (wide,tall,wide,wide)
        valid_shifts = (((2.8,0.),(0.,2.8),(2.8,0.),(2.8,0.)),)
        invalid_shifts = (((2.8,0.),(0.,-2.8),(2.8,0.),(2.8,0.)),)
        scales = (((.08,.14),)*4,)
        chart, rows, anchors, links = face_geometry(outlines,valid_shifts,scales)
        good = closed_elliptical_polygon_loft(rows,chart,corners=anchors,correspondence='corners',bore_map=links)
        self.assertTrue(good.is_valid)
        chart, rows, anchors, links = face_geometry(outlines,invalid_shifts,scales)
        self.assertTrue(all(face.is_valid and len(face.inner_wires())==1 for face in rows))
        with self.assertRaisesRegex(ValueError,'Sections 1 → 2, bore 1: .*outer wall between Loft sections'):
            closed_elliptical_polygon_loft(rows,chart,corners=anchors,correspondence='corners',bore_map=links)


class HollowEllipseHistoryTest(unittest.TestCase):
    def test_outer_corner_resolution_excludes_hole_vertices_and_keeps_old_mode_strict(self):
        graph, loft, _ = graph_recipe()
        row = loft.parameters['sections'][0]
        ident = row['sketch_id']
        source = graph.results[ident]
        profile = source.profiles[row['profile_index']]
        corners = corner_options(ident,source,profile,outer_only=True)
        self.assertEqual({name for name, _, _ in corners}, {'outer0','outer1','outer2'})
        ref = loft.parameters['loft_corner_refs'][0]
        with self.assertRaisesRegex(ValueError,'without holes'):
            resolve_corner(ref,ident,source,profile,())
        broken = [{**ref,'name':'a'},*loft.parameters['loft_corner_refs'][1:]]
        with self.assertRaisesRegex(ValueError,'missing, smooth, or ambiguous'):
            graph.inserting(len(graph.features),[replace(loft,parameters={**loft.parameters,'loft_corner_refs':broken})])

    def test_written_archive_replays_both_recipe_parts_and_rejects_mismatched_labels(self):
        graph, loft, _ = graph_recipe()
        built = graph.inserting(len(graph.features), [loft])
        old_graph, old_step, _, _, _ = simple_recipe()
        old_built = old_graph.inserting(len(old_graph.features), [old_step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'variable-hollow-ring.fcad')
            for source, original, rejected in ((built, loft, 533), (old_built, old_step, 535)):
                save_snapshot(file, source.latest_solid, [], [], feature_graph=source)
                loaded = load_snapshot(file, include_feature_graph=True)[-1]
                self.assertEqual(loaded.feature_step(original.id),original)
                self.assertAlmostEqual(volume(loaded.latest_solid),volume(source.latest_solid),delta=1.e-7)
                with ZipFile(file) as copied:
                    files = {name: copied.read(name) for name in copied.namelist()}
                manifest = json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'], ELLIPTICAL_POLYGON_COMBINED_ARCHIVE if original is loft else 532)
                manifest['version'] = rejected
                files['manifest.json'] = json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for name, data in files.items():
                        archive.writestr(name,data)
                with self.assertRaisesRegex(ValueError,'combined Elliptical Closed Polygon archive'):
                    load_snapshot(file)


class HollowEllipseViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_real_panel_authoring_requires_both_pickers_updates_without_document_mutation(self):
        graph, step, datum = graph_recipe()
        manager = self.fixture(graph)
        keys = [(row['sketch_id'], row['profile_index']) for row in step.parameters['sections']]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(keys, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.closed.setChecked(True)
        mode = dialog.ring_sections
        mode.setCurrentIndex(mode.findData('elliptical_resample_bores'))
        self.assertTrue(dialog.match_corners.isChecked())
        dialog.ellipse_datum.setCurrentIndex(dialog.ellipse_datum.findData(datum.id))
        self.assertTrue(dialog.ellipse_radius_inputs['x_radius'].apply_input('13 mm'))
        self.assertTrue(dialog.ellipse_radius_inputs['y_radius'].apply_input('7 mm'))
        self.assertFalse(dialog.ok.isEnabled())
        for row, ref in enumerate(step.parameters['loft_corner_refs']):
            dialog.order.setCurrentRow(row)
            i = dialog.corner_choices.findData(ref)
            self.assertGreater(i,0)
            dialog.corner_choices.setCurrentIndex(i)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.match_holes.setChecked(True)
        for level, left, right in step.parameters['hole_matches']:
            dialog.match_interval.setCurrentIndex(level)
            for side, key in enumerate((left,right)):
                actor = next(actor for actor, location in dialog.hole_actors.items() if location == (side,key))
                with patch.object(manager,'_pick_actor',return_value=SimpleNamespace(GetActor=lambda:actor)):
                    dialog._pick_hole()
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        candidate = dialog.candidate
        authored = candidate.features[-1]
        for field in ('loft_corner_refs','hole_matches'):
            self.assertEqual(authored.parameters[field],step.parameters[field])
        self.assertEqual(authored.parameters[ELLIPTICAL_POLYGON_RING]['correspondence'],'resample')
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=True)
        edit = LoftDialog(manager,feature_id=authored.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertEqual(edit.ring_sections.currentData(),'elliptical_resample_bores')
        self.assertIn('4 → 1', edit.match_interval.itemText(3))
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
