"""Exact G1/G2 continuation against every finite native polygon wall."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.polygon_direction_loft import POLYGON_DIRECTION
from UI.model.polygon_loft_wall_support import POLYGON_WALL_ARCHIVE, POLYGON_WALL_ENDS
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.variable_ring_loft import sew_periodic_solid
from test_polygon_direction_loft import native_slopes
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def regular(n, apothem, z, xy=(0.,0.)):
    r = apothem/math.cos(math.pi/n)
    return tuple((xy[0]+r*math.cos(i*math.tau/n), xy[1]+r*math.sin(i*math.tau/n), z) for i in range(n))


def face_of(points):
    return cad.Face(cad.Wire.make_polygon(points, close=True))


def frustum(a, b):
    panels = [face_of(a).wrapped, face_of(b).wrapped]
    for i in range(len(a)):
        j = (i+1) % len(a)
        panels.append(face_of((a[i], a[j], b[j], b[i])).wrapped)
    return sew_periodic_solid(panels, 1.e-7)


def stock(slope=.22):
    return frustum(regular(5, 4.-4.*slope,-4.), regular(5,4.,0.))


def wall_graph():
    features, sections = [], []
    for z, radius in ((0., 4.), (6., 5.1), (14., 5.6)):
        plane = Feature.create('Station', 'datum_plane', {'origin': [0.,0.,z]})
        polygon = regular(5,radius,z)
        sketch = Feature.create('Pentagonal section', 'planar_sketch', {
            'points': dict(zip('abcde', ([x,y] for x,y,_ in polygon), strict=True)),
            'entities': [{'type':'line', 'points':list('abcdea')}],
        }, plane.id)
        features.extend((plane,sketch))
        sections.append({'sketch_id':sketch.id, 'profile_index':0})
    support = Feature.create('Five exact start walls', 'extrude', {
        'profile_index': 0, 'distance': -4., 'along_sketch_normal': True,
        'operation': 'new_body', 'taper': 'draft',
    }, sections[0]['sketch_id'])
    graph = FeatureGraph([*features, support], {'influence':1.4, 'draft': f'{math.degrees(math.atan(.22))} deg'})
    name, = graph.body_names[support.id]
    step = Feature.create('Tangent wall loft', 'loft', {
        'sections': sections, 'base_id': support.id, POLYGON_DIRECTION:True,
        POLYGON_WALL_ENDS:{'start':{'mode':'curvature','source_id':support.id,'body':name,'weight':'influence'}},
    })
    return graph, support, sections, step


class PolygonWallGeometryTest(unittest.TestCase):
    def test_native_derivatives_match_every_finite_planar_wall_at_both_ends(self):
        profiles = [face_of(regular(5,4.,0.)), face_of(regular(5,5.,7.)), face_of(regular(5,5.5,14.))]
        walls = {
            'start': ('curvature', stock(), .6),
            'end': ('tangent', frustum(regular(5,5.5,14.), regular(5,5.5-4*.14,18.)), 2.),
        }
        first = build_sketch_loft(profiles, polygon_direction=True, polygon_walls=walls)
        weights = {side:(mode, source, 3. if side == 'start' else .5)
                   for side,(mode,source,_) in walls.items()}
        second = build_sketch_loft(profiles, polygon_direction=True, polygon_walls=weights)
        self.assertNotAlmostEqual(first.volume, second.volume, places=5)
        for solid in (first, second):
            self.assertTrue(solid.is_valid)
            for section, expected in ((profiles[0],.22),(profiles[-1],-.14)):
                measured = native_slopes(solid, section)
                self.assertEqual(len(measured), 5)
                for slope, curvature in measured:
                    self.assertAlmostEqual(slope, expected, places=8)
                    self.assertAlmostEqual(curvature, 0., places=8)

    def test_preserves_through_bore_when_its_complete_planar_walls_are_supported(self):
        left = frustum(regular(5,4.,-4.), regular(5,4.,0.))
        # The bore's three planar walls expand toward the Loft entrance.
        cutter = frustum(regular(3,.7,-5.), regular(3,1.42,1.))
        support = left.cut(cutter).solids()[0]
        sections = [cad.Face(face_of(regular(5,4.,0.)).outer_wire(),
                             [face_of(regular(3,1.3,0.)).outer_wire()]),
                    cad.Face(face_of(regular(5,5.,9.)).outer_wire(),
                             [face_of(regular(3,1.4,9.)).outer_wire()])]
        result = build_sketch_loft(sections, polygon_direction=True,
                                   polygon_walls={'start':('curvature',support,1.)})
        self.assertFalse(result.is_inside((0.,0.,4.)))
        self.assertTrue(result.is_inside((3.6,0.,4.)))
        slopes = native_slopes(result, sections[0], bore=True)
        self.assertEqual(len(slopes), 3)
        for slope, curvature in slopes:
            self.assertAlmostEqual(slope, .12, places=8)
            self.assertAlmostEqual(curvature, 0., places=8)
        with self.assertRaisesRegex(ValueError, 'every rim edge'):
            build_sketch_loft(sections, polygon_direction=True,
                              polygon_walls={'start':('curvature',left,1.)})

    def test_refuses_inward_partial_or_offset_support_and_same_end_conflicts(self):
        sections = [face_of(regular(5,4.,0.)), face_of(regular(5,5.,9.))]
        for wall in (stock().translate((.02,0.,0.)), frustum(regular(5,4.,0.), regular(5,4.,4.)),
                     cad.Solid.make_cylinder(4.,4.,cad.Plane((0.,0.,-4.)))):
            with self.subTest(wall=wall), self.assertRaisesRegex(ValueError, 'every rim edge'):
                build_sketch_loft(sections, polygon_direction=True,
                                  polygon_walls={'start':('tangent',wall,1.)})
        with self.assertRaisesRegex(ValueError, 'influence weights'):
            build_sketch_loft(sections, polygon_direction=True, takeoff={'start':(84.,1.)},
                              polygon_walls={'start':('curvature',stock(),1.)})

    def test_archive_and_changed_wall_slope_rebuild_via_stable_body_lineage(self):
        graph, support, sections, step = wall_graph()
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {support.id, *(row['sketch_id'] for row in sections)})
        self.assertIn(step.id, built.with_suppression([support.id],True).blocked)
        with TemporaryDirectory() as loc:
            file = Path(loc,'wall-loft.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),POLYGON_WALL_ARCHIVE)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),built.to_data())
            with ZipFile(file) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            manifest['version'] = POLYGON_WALL_ARCHIVE-1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(file,'w') as old:
                for name,data in files.items():
                    old.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Polygon Loft wall archive'):
                load_snapshot(file,include_feature_graph=True)
        previous_volume = loaded.latest_solid.volume
        loaded.set_parameters({'draft': f'{math.degrees(math.atan(.12))} deg', 'influence': 1.4})
        changed = loaded
        section = changed.results[sections[0]['sketch_id']].profiles[0]
        sides = native_slopes(changed.latest_solid.solids()[-1], section)
        self.assertEqual(len(sides),5)
        self.assertTrue(all(abs(slope-.12)<1.e-8 for slope,_ in sides))
        self.assertNotAlmostEqual(changed.latest_solid.volume, previous_volume)


class PolygonWallViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_finite_wall_choice_actual_panel_history_and_one_undo(self):
        graph, support, sections, _ = wall_graph()
        manager = self.fixture(graph)
        selected = [(row['sketch_id'], row['profile_index']) for row in sections]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(selected, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.polygon_direction.setChecked(True)
        mode, target, weight = dialog.polygon_wall_fields['start']
        mode.setCurrentIndex(mode.findData('curvature'))
        self.assertFalse(dialog.ok.isEnabled())
        target.setCurrentIndex(target.findData({'source_id':support.id,'body':graph.body_names[support.id][0]}))
        weight.setValue(2.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        self.assertIs(manager.parametric_graph,graph)
        candidate, step = dialog.candidate, dialog.candidate.features[-1]
        self.assertTrue(step.parameters[POLYGON_DIRECTION])
        self.assertEqual(step.parameters[POLYGON_WALL_ENDS]['start']['mode'],'curvature')
        dialog.accept()
        manager.install_parametric_graph(candidate)
        edit = LoftDialog(manager,feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        edit_mode, edit_body, edit_weight = edit.polygon_wall_fields['start']
        self.assertEqual(edit_mode.currentData(),'curvature')
        self.assertEqual(edit_body.currentData(),target.currentData())
        edit_weight.setValue(.5)
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertNotAlmostEqual(edit.candidate.latest_solid.volume,candidate.latest_solid.volume)
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
