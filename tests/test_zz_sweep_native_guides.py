"""Native rail identity, circular motion, exact guide-trim proof, and UI transactions."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.sweep_dialog import SweepDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.geometry_references import make_reference
from UI.model.plane_along_path import path_plane_references
from UI.model.sketch_sweep import RAIL_PREFIX, build_sketch_sweep, sweep_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sweep_guide_certificate import (
    CERTIFIED_GUIDE_SURFACE, certify_native_curved_edges, certify_planar_guide,
)
from UI.model.sweep_model_rail import (
    CIRCULAR_CHAIN_ARCHIVE, CIRCULAR_RAIL, MODEL_GUIDE_RAIL, matched_circular_transport, native_guide_references,
    oriented_native_wire, rebuild_model_guide, validate_model_guide,
)
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def arc(radius, start=0., end=125., height=0., x=0., y=0.):
    return cad.Edge.make_circle(radius, plane=cad.Plane((x,y,height)), start_angle=start, end_angle=end)


def round_section(station=12., *, hole=True, width=4.):
    frame = cad.Plane((station,0,0), x_dir=(1,0,0), z_dir=(0,-1,0))
    outer = cad.Wire.make_rect(width, 4., frame)
    return cad.Face(outer, [cad.Wire.make_circle(.72, frame)] if hole else [])


def frozen(name, shape):
    return Feature.create(name, 'frozen_body', {'brep': encode_body(shape)})


def circle_pair_graph():
    shell = cad.Solid.make_cylinder(16., 4., cad.Plane.XY, angle=130.).cut(cad.Solid.make_cylinder(9., 4.))
    stock = frozen('Annular guide', shell)
    prof_plane = Feature.create('Start meridian','datum_plane',
                                {'origin':[16.,0.,0.],'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    profile = Feature.create('Closed section','planar_sketch',{'points':{'C':[0.,0.]},
                    'entities':[{'type':'circle','center':'C','radius':1.2}]}, prof_plane.id)
    graph = FeatureGraph([stock, prof_plane, profile], {'travel':'.5'})
    part = graph.results[stock.id]
    edges = tuple(part.edges())

    def at(radius):
        return next(i for i, edge in enumerate(edges)
                    if edge.geom_type == cad.GeomType.CIRCLE and abs(edge.radius-radius)<1.e-6
                    and abs(edge.position_at(.5).Z)<1.e-6)

    return graph, stock, profile, at(16.), at(9.)


def segmented_circle_graph():
    plane = Feature.create('XY bearing plane', 'datum_plane', {})
    guide_plane = Feature.create('Parallel rail plane', 'datum_plane', {'origin': [0., 0., 3.]})
    station = Feature.create('Start meridian', 'datum_plane',
                             {'origin': [12., 0., 0.], 'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.]})
    profile = Feature.create('Annular section', 'planar_sketch', {
        'points': {'C': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'C', 'radius': 'outer'},
                     {'type': 'circle', 'center': 'C', 'radius': .6}],
    }, station.id)

    def run(name, support, radius, breaks):
        points, entities = {}, []
        for i, (start, stop) in enumerate(zip(breaks, breaks[1:])):
            for key, angle in ((f'p{i}', start), (f'p{i+1}', stop), (f'm{i}', (start + stop) / 2.)):
                points[key] = [radius * math.cos(math.radians(angle)), radius * math.sin(math.radians(angle))]
            entities.append({'type': 'arc', 'points': [f'p{i}', f'p{i+1}', f'm{i}']})
        return Feature.create(name, 'planar_sketch', {'points': points, 'entities': entities}, support.id)

    path = run('Two path arcs', plane, 12., (0., 96., 225.))
    rail = run('Three guide arcs', guide_plane, 14., (0., 63., 151., 225.))
    graph = FeatureGraph([plane, guide_plane, station, profile, path, rail], {'travel': '.7', 'outer': 1.8})
    path_keys = tuple(key for key, _ in sweep_curves({path.id: graph.results[path.id]}))
    rail_keys = tuple(key for key, _ in sweep_curves({rail.id: graph.results[rail.id]}))
    section = graph.results[profile.id]
    annulus = next(i for i, face in enumerate(section.profiles) if face.inner_wires())
    return graph, profile, annulus, path_keys, rail_keys


def model_straight_graph():
    solid = cad.Solid.make_box(4., 3., 10., cad.Plane((8.,0.,0.)))
    stock = frozen('Rail support', solid)
    xy = Feature.create('Profile support', 'datum_plane', {})
    section = Feature.create('Annular Section', 'planar_sketch', {'points':{'C':[0.,0.]},
        'entities':[{'type':'circle','center':'C','radius':2.}, {'type':'circle','center':'C','radius':.75}]},xy.id)
    xz = Feature.create('Path support','datum_plane',{'x_dir':[1.,0.,0.],'normal':[0.,-1.,0.]})
    path = Feature.create('Axis path','planar_sketch',{'points':{'a':[0,0],'b':[0,10]},
        'entities':[{'type':'line','points':['a','b']}]},xz.id)
    graph = FeatureGraph([stock,xy,section,xz,path], {'fraction':'.6'})
    rail_index = next(i for i,e in enumerate(graph.results[stock.id].edges())
                      if abs(e.length-10.)<1.e-6 and abs(e.position_at(.5).Y)<1.e-6)
    key, = dict(sweep_curves({path.id: graph.results[path.id]}))
    return graph, stock, section, key, rail_index


class CircularGuideGeometryTest(unittest.TestCase):
    def test_rational_round_transport_preserves_holes_and_partial_exact_volume(self):
        section = round_section()
        main = arc(12.,0,125)
        guide = arc(16.,0,125,height=3.).reversed()
        for mode in ('none','scale','stretch'):
            result = build_sketch_sweep(section, [], {}, model_path=[main], model_guide=[guide], fraction=.55,
                                       circular_rail=True, scaling=mode)
            self.assertEqual(len(result.solids()),1)
            self.assertAlmostEqual(result.volume, section.area * 12. * math.radians(125*.55), places=6)
            caps = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE and face.inner_wires()]
            self.assertEqual(len(caps),2)
            self.assertTrue(all(abs(cap.area-section.area) < 1.e-7 for cap in caps))

    def test_axially_offset_chains_transport_across_different_internal_stations(self):
        section = round_section()
        path = [arc(12., 0., 60.), arc(12., 60., 170.), arc(12., 170., 240.)]
        rail = [arc(9., 0., 120., height=4.), arc(9., 120., 240., height=4.)]
        for reverse in (False, True):
            for fraction in (.2, .5, .91, 1.):
                with self.subTest(reverse=reverse, fraction=fraction):
                    ordered = [edge.reversed() for edge in reversed(rail)] if reverse else rail
                    proof = matched_circular_transport(section, path, ordered)
                    solid = proof.result(section, fraction)
                    self.assertAlmostEqual(solid.volume, section.area * 12. * math.radians(240. * fraction), places=6)
                    caps = [face for face in solid.faces() if face.geom_type == cad.GeomType.PLANE and face.inner_wires()]
                    end = section.rotate(cad.Axis.Z, 240. * fraction)
                    self.assertTrue(any(abs(face.intersect(end).area - section.area) < 1.e-6
                                        for face in caps if face.intersect(end) is not None))
                    self.assertEqual(len(caps), 2)

    def test_segmented_guides_reject_gaps_kinks_backtracking_and_full_turns(self):
        section = round_section()
        path = [arc(12., 0., 80.), arc(12., 80., 240.)]
        first = arc(16., 0., 120.)
        cases = [
            ([first, arc(16., 121., 240.)], 'without any gap'),
            ([first, arc(16., 120., 240., height=.01)], 'one circular support'),
            ([first, arc(16., 10., 120.).reversed()], 'reverse or overlap'),
            ([first, arc(16., 120., 240.), arc(16., 240., 360.)], 'full turn'),
            ([first, cad.Edge.make_line(first.position_at(1.), (4., 4., 0.))], 'open circular'),
        ]
        for rail, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                matched_circular_transport(section, path, rail)
        with self.assertRaisesRegex(ValueError, 'sixteen'):
            matched_circular_transport(section, path, [arc(16., a, a + 1.) for a in range(17)])

    def test_major_arc_and_backward_spine_recover_the_correct_start(self):
        main = arc(12.,0,236).reversed()
        guide = arc(8.,0,236)
        section = round_section()
        paired = build_sketch_sweep(section, [], {}, model_path=[main], model_guide=[guide], circular_rail=True,
                                    fraction=.6)
        self.assertAlmostEqual(paired.volume, section.area * 12. * math.radians(236*.6), places=6)
        self.assertGreater(paired.bounding_box().max.Y, 12)

    def test_refuses_swapped_station_shift_or_same_path(self):
        start = round_section()
        main = arc(12)
        for guide, clue in ((arc(14,20,145),'stations'),(arc(14,0,130),'same angle'),
                            (arc(14,x=.1),'axis'),(arc(12),'separate')):
            with self.subTest(clue=clue), self.assertRaisesRegex(ValueError,clue):
                matched_circular_transport(start,[main],[guide])
        with self.assertRaisesRegex(ValueError,'axis'):
            matched_circular_transport(round_section(width=30),[main],[arc(16)]).result(round_section(width=30),.6)

    def test_rotated_section_retains_exact_annular_transport(self):
        transform = cad.Pos(3.,-8.,14.) * cad.Rot(35,12,61)
        section = round_section().moved(transform)
        main = arc(12).moved(transform)
        guide = arc(16,height=3).moved(transform)
        proof = matched_circular_transport(section,[main],[guide])
        result = proof.result(section,.25)
        self.assertAlmostEqual(result.volume,section.area * 12. * math.radians(125*.25),places=6)

    def test_native_line_direction_and_rail_intersection_check_is_not_visual(self):
        path = [cad.Edge.make_line((0,0,0),(0,0,10))]
        face = cad.Face.make_rect(3,4)
        guide = [cad.Edge.make_line((8,0,10),(8,0,0))]
        rail = oriented_native_wire(face,path,guide)
        self.assertAlmostEqual(rail.position_at(0).Z,0.)
        self.assertAlmostEqual(rail.position_at(1).Z,10.)
        with self.assertRaisesRegex(ValueError,'intersects'):
            oriented_native_wire(face,path,[cad.Edge.make_line((-1,0,0),(2,0,10))])
        with self.assertRaisesRegex(ValueError,'planes'):
            oriented_native_wire(face,path,[cad.Edge.make_line((8,0,0),(8,0,8))])


class NativeSweepGuidePersistenceTest(unittest.TestCase):
    def test_exact_native_arc_rebuilds_after_saved_fraction_change_and_undo(self):
        graph, stock, section, path_index, rail_index = circle_pair_graph()
        loaded_stock = graph.results[stock.id]
        names = graph.body_names[stock.id]
        rail = native_guide_references(loaded_stock,stock.id,names,[rail_index])
        path = path_plane_references(loaded_stock,stock.id,names,path_index,extended=True)
        step = Feature.create('Native arc sweep', 'sweep', {'solid_path':path, MODEL_GUIDE_RAIL:rail,
                              'profile':0,'fraction':'travel','base_id':stock.id,CIRCULAR_RAIL:True},section.id)
        result = graph.inserting(len(graph.features),[step])
        self.assertEqual(feature_dependencies(step),{stock.id,section.id})
        self.assertTrue(result.latest_solid.solids()[0].is_same(loaded_stock.solids()[0]))
        expected = math.pi*1.2**2*16.*math.radians(65.)
        self.assertAlmostEqual(result.latest_solid.solids()[-1].volume,expected,places=6)
        self.assertIn(step.id,result.with_suppression([stock.id],True).blocked)
        with TemporaryDirectory() as directory:
            path = Path(directory)/'arc-guide.fcad'
            save_snapshot(path,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(path),268)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
            reopened.set_parameters({'travel':'.25'})
            self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume,expected*.5,places=6)
            only_redo = Path(directory)/'guide-redo.fcad'
            save_snapshot(only_redo,graph.latest_solid,[],[],feature_graph=graph,
                          graph_history={'undo':[],'redo':[result.to_data()]})
            self.assertEqual(archive_version(only_redo),268)
            forged = Path(directory)/'old-guide.fcad'
            with ZipFile(only_redo) as original, ZipFile(forged,'w') as downgraded:
                for name in original.namelist():
                    data = original.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        manifest['version'] = 266
                        data = json.dumps(manifest).encode()
                    downgraded.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Sweep guide archive'):
                load_snapshot(forged,include_feature_graph=True)

    def test_sketch_arc_chains_keep_archive_links_parameters_and_downgrade_guard(self):
        graph, profile, index, path, rail = segmented_circle_graph()
        self.assertEqual((len(path), len(rail)), (2, 3))
        selection = ActionManager.profile_selection_parameters(graph.results[profile.id], index)
        step = Feature.create('Segmented guide', 'sweep', {
            **selection, 'path': list(map(list, path)), 'guide': list(map(list, rail)),
            CIRCULAR_RAIL: True, 'rail_scaling': 'scale', 'fraction': 'travel',
        }, profile.id)
        result = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {profile.id, path[0][0], rail[0][0]})
        area = math.pi * (1.8**2 - .6**2)
        self.assertAlmostEqual(result.latest_solid.volume, area * 12. * math.radians(225. * .7), places=6)
        with TemporaryDirectory() as loc:
            saved = Path(loc, 'segmented-sweep.fcad')
            save_snapshot(saved, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(saved), CIRCULAR_CHAIN_ARCHIVE)
            loaded = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), result.to_data())
            loaded.set_parameters({'travel': '.4', 'outer': 2.1})
            self.assertAlmostEqual(loaded.latest_solid.volume, math.pi * (2.1**2 - .6**2) * 12.
                                   * math.radians(225. * .4), places=6)
            downgraded = Path(loc, 'not-supported.fcad')
            with ZipFile(saved) as original, ZipFile(downgraded, 'w') as old:
                for file in original.namelist():
                    data = original.read(file)
                    if file == 'manifest.json':
                        manifest = json.loads(data)
                        manifest['version'] = CIRCULAR_CHAIN_ARCHIVE - 1
                        data = json.dumps(manifest).encode()
                    old.writestr(file, data)
            with self.assertRaisesRegex(ValueError, 'circular Sweep chain archive'):
                load_snapshot(downgraded, include_feature_graph=True)

    def test_native_line_rail_and_linked_sketch_path_keep_section_dimensions(self):
        graph, stock, section, path_key, rail_index = model_straight_graph()
        rail = native_guide_references(graph.results[stock.id],stock.id,graph.body_names[stock.id],[rail_index])
        step = Feature.create('Native straight rail','sweep',{'profile':0,'path':[list(path_key)],
                              MODEL_GUIDE_RAIL:rail,RAIL_PREFIX:True,'fraction':'fraction','base_id':stock.id,
                              'rail_scaling':'scale'},section.id)
        graph = graph.inserting(len(graph.features),[step])
        expected = math.pi*(4.-.75**2)*6.
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume,expected,places=6)
        graph.set_parameters({'fraction':'.3'})
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume,expected/2.,places=6)
        with self.assertRaisesRegex(ValueError,'one sketch guide'):
            graph.replacing(replace(step,parameters={**step.parameters,'guide':[list(path_key)]}))

    def test_saved_chain_tracks_original_body_after_reordering_neighbors(self):
        body = cad.Solid.make_box(4.,7.,10.)
        neighbor = body.moved(cad.Pos(25,0,0))
        original = cad.Part([body,neighbor])
        native_edges = original.edges()
        first = next(i for i, e in enumerate(native_edges)
                     if abs(e.length-10.)<1.e-7 and e.center().X<5. and e.center().Y<1.)
        hinge = max((native_edges[first].position_at(t) for t in (0.,1.)),key=lambda p:p.Z)
        second = next(i for i,e in enumerate(native_edges) if abs(e.length-7.)<1.e-7
                      and any((hinge-e.position_at(t)).length<1.e-7 for t in (0.,1.)))
        recipe = native_guide_references(original,'stock',['target','unrelated'],[first,second])
        self.assertEqual(len(recipe),3)
        self.assertTrue(all(row['track_survivors'] is False for row in recipe))
        moved = body.moved(cad.Pos(5,-3,4)*cad.Rot(30,23,18))
        rebuilt = rebuild_model_guide(recipe,{'stock':cad.Part([neighbor,moved])},{'stock':['unrelated','target']})
        self.assertAlmostEqual(sum(edge.length for edge in rebuilt),17.)
        self.assertLess((rebuilt[0].position_at(1)-rebuilt[1].position_at(0)).length,1.e-7)
        with self.assertRaises(ValueError):
            rebuild_model_guide(recipe,{'stock':cad.Part([neighbor])},{'stock':['unrelated']})
        with self.assertRaisesRegex(ValueError,'one body'):
            validate_model_guide([recipe[0],{**recipe[-1],'body_id':'other'}])


class ExactGuideTrimTest(unittest.TestCase):
    def test_narrow_hole_between_sampling_witnesses_is_rejected(self):
        outer = cad.Wire.make_rect(24.,12.)
        tiny_hole = cad.Wire.make_circle(.045, cad.Plane((.51,0,0)))
        guide = cad.Face(outer,[tiny_hole])
        through = cad.Edge.make_line((-9,0,0),(9,0,0))
        with self.assertRaisesRegex(ValueError,'hole'):
            certify_planar_guide((through,),guide)
        certify_planar_guide((cad.Edge.make_line((-9,.2,0),(9,.2,0)),),guide)

    def test_tangent_and_coincident_boundary_pass_but_overhang_does_not(self):
        face = cad.Face.make_rect(20.,20.)
        certify_planar_guide([cad.Edge.make_line((-7,10,0),(9,10,0))],face)
        with self.assertRaisesRegex(ValueError,'trim'):
            certify_planar_guide([cad.Edge.make_line((-11,10,0),(9,10,0))],face)
        with self.assertRaisesRegex(ValueError,'supporting plane'):
            certify_planar_guide([cad.Edge.make_line((-9,10,.05),(9,10,.05))],face)

    def test_exact_curved_guide_checks_actual_incidence_not_world_coincidence(self):
        solid = cad.Solid.make_cylinder(8.,10.,angle=110.)
        support = next(face for face in solid.faces() if face.geom_type==cad.GeomType.CYLINDER)
        actual = next(edge for edge in support.edges() if edge.geom_type==cad.GeomType.CIRCLE)
        certify_native_curved_edges([actual],support)
        detached = cad.Edge.make_circle(actual.radius,plane=cad.Plane((0,0,5.)),start_angle=10.,end_angle=90.)
        with self.assertRaisesRegex(ValueError,'native boundary'):
            certify_native_curved_edges([detached],support)

    def test_trimmed_fraction_can_stop_before_planar_hole(self):
        plane = cad.Plane((0,0,0),z_dir=(0,0,1))
        outer = cad.Wire.make_rect(24.,12.,plane)
        hole = cad.Wire.make_circle(.12,cad.Plane((2.1,0,0)))
        support = cad.Face(outer,[hole])
        edge = cad.Edge.make_line((-8,0,0),(8,0,0))
        face = cad.Face.make_rect(2.,2.,cad.Plane((-8,0,0),z_dir=(1,0,0)))
        shortened = build_sketch_sweep(face,[],{},model_path=[edge],support=support,certified_surface=True,
                                       fraction=.5)
        self.assertAlmostEqual(shortened.volume,32.,places=5)
        with self.assertRaisesRegex(ValueError,'hole'):
            build_sketch_sweep(face,[],{},model_path=[edge],support=support,certified_surface=True)


class NativeGuideViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(680, 520))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        return manager

    @staticmethod
    def pick(dialog, index):
        class Picker:
            def __init__(self, actor):
                self.actor = actor

            def GetActor(self):
                return self.actor

        actor = next(actor for actor, value in dialog.actors.items() if value == index)
        with patch.object(dialog.manager, '_pick_actor', return_value=Picker(actor)):
            dialog.scene_click()

    def test_clear_each_sweep_picker_keeps_the_other_inputs_and_draft(self):
        graph, stock, profile, path_index, rail_index = circle_pair_graph()
        original = graph.to_data()
        manager = self.fixture(graph)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(profile.id, 0)], [])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.edge_button.click()
        self.pick(dialog, path_index)
        dialog.native_rail_button.click()
        self.pick(dialog, rail_index)
        dialog.finish_rail.click()
        dialog.exact_round_rail.setChecked(True)
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        rail = dialog.model_guide
        dialog.path_picker.clear_button.click()
        self.assertIsNone(dialog.solid_path)
        self.assertEqual(dialog.path, [])
        self.assertEqual(dialog.profile, (profile.id, 0))
        self.assertEqual(dialog.model_guide, rail)
        self.assertTrue(dialog.exact_round_rail.isChecked())
        self.assertIsNone(dialog.preview)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertFalse(dialog.path_picker.clear_button.isEnabled())

        dialog.edge_button.click()
        self.pick(dialog, path_index)
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        path = dialog.solid_path
        dialog.section_picker.clear_button.click()
        self.assertIsNone(dialog.profile)
        self.assertIsNone(dialog.candidate)
        self.assertEqual(dialog.solid_path, path)
        self.assertEqual(dialog.model_guide, rail)
        self.assertTrue(dialog.choosing_profile)
        self.assertFalse(dialog.section_picker.clear_button.isEnabled())

        # Clearing a rail before reselecting a section must not reconstruct
        # a preview from absent section geometry.
        dialog.clear_rail.click()
        self.assertIsNone(dialog.model_guide)
        self.assertEqual(dialog.solid_path, path)
        self.assertTrue(dialog.choosing_profile)
        self.assertFalse(dialog.exact_round_rail.isChecked())
        self.assertFalse(dialog.ok.isEnabled())
        self.assertFalse(dialog.clear_rail.isEnabled())
        self.pick(dialog, (profile.id, 0))
        self.assertEqual(dialog.profile, (profile.id, 0))
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        self.assertEqual(graph.to_data(), original)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_native_rail_draft_cancel_then_apply_and_edit_exact_arc(self):
        graph, stock, profile, path_index, rail_index = circle_pair_graph()
        starting = graph.to_data()
        manager = self.fixture(graph)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(profile.id,0)],[])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.edge_button.click()
        self.pick(dialog,path_index)
        self.assertIsNotNone(dialog.solid_path,dialog.message.text())
        dialog.native_rail_button.click()
        self.pick(dialog,rail_index)
        self.assertTrue(dialog.finish_rail.isEnabled())
        self.assertFalse(dialog.ok.isEnabled())
        self.assertTrue(dialog.cancel_geometry_pick())
        self.assertIsNone(dialog.model_guide)
        self.assertFalse(dialog.rail_pending)
        self.assertEqual(manager.parametric_graph.to_data(),starting)

        dialog.native_rail_button.click()
        self.pick(dialog,rail_index)
        dialog.finish_rail.click()
        dialog.exact_round_rail.setChecked(True)
        dialog.fraction.setValue(.5)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        self.assertFalse(dialog.preview.GetPickable())
        args = dialog.edited_feature.parameters
        self.assertTrue(args[CIRCULAR_RAIL])
        self.assertTrue(args[MODEL_GUIDE_RAIL])
        self.assertFalse(args.get('guide'))
        dialog.native_rail_button.click()
        self.pick(dialog,rail_index)
        self.assertFalse(dialog.finish_rail.isEnabled())
        self.assertTrue(dialog.cancel_geometry_pick())
        self.assertEqual(dialog.edited_feature.parameters[MODEL_GUIDE_RAIL],args[MODEL_GUIDE_RAIL])
        self.assertIs(manager.parametric_graph,graph)
        candidate, step = dialog.candidate, dialog.edited_feature
        dialog.accept()
        self.assertIsNone(dialog.preview)
        self.assertFalse(dialog.actors)
        manager.install_parametric_graph(candidate,record=True)
        edit = SweepDialog(manager,feature=step)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertTrue(edit.exact_round_rail.isChecked())
        self.assertEqual(edit.model_guide,args[MODEL_GUIDE_RAIL])
        previous = candidate.latest_solid.solids()[-1].volume
        edit.fraction.setValue(.25)
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertAlmostEqual(edit.result_shape.solids()[-1].volume,previous*.5)
        edit.reject()
        self.assertIs(manager.parametric_graph,candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),starting)

    def test_segmented_sketch_guide_review_commit_and_edit_with_different_breaks(self):
        graph, profile, index, path, rail = segmented_circle_graph()
        manager = self.fixture(graph)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(profile.id, index)], list(path))):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.toggle_guide()
        for key in rail:
            self.pick(dialog, key)
        dialog.exact_round_rail.setChecked(True)
        dialog.scaling.setCurrentIndex(dialog.scaling.findData('stretch'))
        dialog.fraction.setValue(.8)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertTrue(dialog.preview is not None and not dialog.preview.GetPickable())
        candidate, step = dialog.candidate, dialog.edited_feature
        self.assertEqual(step.parameters['path'], list(map(list, path)))
        self.assertEqual(step.parameters['guide'], list(map(list, rail)))
        self.assertTrue(step.parameters[CIRCULAR_RAIL])
        self.assertIs(manager.parametric_graph, graph)
        volume = candidate.latest_solid.volume
        dialog.accept()
        manager.install_parametric_graph(candidate, record=True)
        editor = SweepDialog(manager, feature=step)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertTrue(editor.exact_round_rail.isChecked())
        editor.fraction.setValue(.25)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertAlmostEqual(editor.result_shape.volume, volume * .25 / .8, places=6)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_enter_native_rail_mode_clears_preview_apply_and_preserves_hidden_scope(self):
        graph, stock, profile, path_key, rail_index = model_straight_graph()
        manager = self.fixture(graph)
        with patch.object(manager,'selected_sketch_operation_inputs', return_value=([(profile.id,0)],[path_key])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertTrue(dialog.toggle_model_guide())
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.preview)
        self.pick(dialog,rail_index)
        self.assertTrue(dialog.finish_rail.isEnabled())
        body_id, = graph.body_names[stock.id]
        dialog.update_body_visibility((body_id,))
        self.assertFalse(dialog.finish_rail.isEnabled())
        self.assertFalse(dialog.rail_pending)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)


class CertifiedGuideHistoryTest(unittest.TestCase):
    def test_exact_planar_surface_mode_rebuilds_and_saves_the_exact_support(self):
        stock = frozen('Guide floor', cad.Solid.make_box(20,12,2,cad.Plane((-10.,-6.,-2.))))
        plane = Feature.create('Sweep start','datum_plane',{'origin':[-6.,0.,0.],'normal':[1,0,0],'x_dir':[0,1,0]})
        section = Feature.create('Sweep section','planar_sketch',{'points':{'O':[0.,0.]},
                    'entities':[{'type':'circle','center':'O','radius':.62}]},plane.id)
        xy = Feature.create('Path plane','datum_plane',{})
        path = Feature.create('Guide witness','planar_sketch',{'points':{'A':[-6,0],'B':['last',0]},
                'entities':[{'type':'line','points':['A','B']}]},xy.id)
        graph = FeatureGraph([stock,plane,section,xy,path], {'last':6.})
        solid = graph.results[stock.id]
        face_id = next(i for i,face in enumerate(solid.faces()) if face.normal_at().Z > .99)
        ref = make_reference(stock.id,solid,'face',face_id,graph.body_names[stock.id],body_frame=True)
        ref['track_survivors'] = False
        key, = dict(sweep_curves({path.id:graph.results[path.id]}))
        step = Feature.create('Certified sweep','sweep',{'profile':0,'path':[list(key)],'base_id':stock.id,
                              'guide_surface':{'kind':'face','reference':ref},CERTIFIED_GUIDE_SURFACE:True},section.id)
        built = graph.inserting(len(graph.features),[step])
        self.assertEqual(feature_dependencies(step),{stock.id,section.id,path.id})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume,math.pi*.62**2*12.,places=6)
        with TemporaryDirectory() as directory:
            file = Path(directory)/'certified-guide.fcad'
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),268)
            saved = load_snapshot(file,include_feature_graph=True)[-1]
        saved.set_parameters({'last':4.})
        self.assertAlmostEqual(saved.latest_solid.solids()[-1].volume,math.pi*.62**2*10.,places=6)
        same = saved.to_data()
        with self.assertRaisesRegex(ValueError,'exact guide trim'):
            saved.set_parameters({'last':11.})
        self.assertEqual(saved.to_data(),same)


class ConcentricProfileRegressionTest(unittest.TestCase):
    def test_two_named_radii_share_a_center_without_ambiguous_profile_key(self):
        graph, stock, section, path_key, rail_index = model_straight_graph()
        authored = {'points':{'C':[0.,0.]}, 'entities':[
            {'type':'circle','center':'C','radius':'outside'},
            {'type':'circle','center':'C','radius':'inside'},
        ]}
        graph = FeatureGraph([replace(step,parameters=authored) if step.id == section.id else step
                              for step in graph.features], {'outside':2.,'inside':.75})
        sketch = graph.results[section.id]
        annulus = next(i for i, face in enumerate(sketch.profiles) if face.inner_wires())
        selection = ActionManager.profile_selection_parameters(sketch,annulus)
        self.assertIn('radius_source',selection['profile_key'])
        step = Feature.create('Legacy Sweep with concentric key','sweep',
                              {**selection,'path':[list(path_key)],'base_id':stock.id},section.id)
        built = graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, 10.*math.pi*(4.-.75**2),places=6)
        with TemporaryDirectory() as directory:
            archive = Path(directory)/'concentric.fcad'
            save_snapshot(archive,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(archive),268)
            saved = load_snapshot(archive,include_feature_graph=True)[-1]
        saved.set_parameters({'outside':3.,'inside':.9})
        self.assertAlmostEqual(saved.latest_solid.solids()[-1].volume,10.*math.pi*(9.-.9**2),places=6)
        self.assertIn(selection['profile_key'],saved.results[section.id].profile_keys)

    def test_collinear_native_rail_chain_scales_exactly_as_one_shape(self):
        profile = cad.Face.make_rect(4.,2.)
        path = [cad.Edge.make_line((0,0,0),(0,0,3)),cad.Edge.make_line((0,0,3),(0,0,10))]
        rail = [cad.Edge.make_line((6,0,0),(7.8,0,3)),cad.Edge.make_line((7.8,0,3),(12,0,10))]
        for guide in (rail,[edge.reversed() for edge in reversed(rail)]):
            result = build_sketch_sweep(profile,[],{},model_path=path,model_guide=guide,
                                        fraction=.5,rail_prefix=True,scaling='stretch')
            self.assertAlmostEqual(result.volume,8.*5.*1.25,places=6)
            self.assertAlmostEqual(result.bounding_box().max.Z,5.,places=6)
