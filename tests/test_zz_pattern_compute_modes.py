"""Optimized boundary stages and bounded per-station Adjust recipe replays."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from test_ordered_feature_pattern import fixture, hole_adjust_fixture, inside, ordered
from UI.model.body_pattern import BODY_PATTERN_OPTIONS, MODEL_BODY_PATH
from UI.model.component_spatial_pattern import spatial_path_reference
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.native_face_pattern import _boolean, _volume
from UI.model.ordered_feature_pattern import ADJUST_STRATEGY, ORDERED_FIELD, PLANAR_LIMITS
from UI.model.snapshot import load_snapshot, save_snapshot
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse


def mode(step, value, *, extended=False, **extras):
    options = {**step.parameters[ORDERED_FIELD], 'mode': value, **extras}
    if extended:
        options[ADJUST_STRATEGY] = PLANAR_LIMITS
    return replace(step, parameters={ORDERED_FIELD: options})


def cutter_profile(graph, datum, *, region=(-11., -9., -1., 1.)):
    lx, rx, by, ty = region
    return Feature.create('Rectangular sketch', 'planar_sketch',
                          {'points': {'a': [lx,by], 'b': [rx,by], 'c': [rx,ty], 'd': [lx,ty]},
                           'entities': [{'type': 'line','points': list(edge)} for edge in ('ab','bc','cd','da')]}, datum.id)


def extrude_for_adjust(graph, baseline, *, region=(-11., -9., -1., 1.)):
    source = graph.results[baseline.id]
    slope = next(i for i, face in enumerate(source.faces()) if face.normal_at().Z < -.8)
    ref = make_reference(baseline.id, source, 'face', slope, graph.body_names[baseline.id], body_frame=True)
    datum = Feature.create('Placement plane', 'datum_plane', {'origin':[0.,0.,12.]})
    sketch = cutter_profile(graph, datum, region=region)
    operation = Feature.create('Cut to slope', 'extrude', {
        'profiles': [{'profile_index':0}], 'operation':'cut', 'base_id':baseline.id,
        'reverse':True, 'extent':'to_object', 'target':{'kind':'face','reference':ref},
        'distance':0.}, sketch.id)
    return graph.inserting(len(graph.features), [datum, sketch, operation]), operation


def headed_fixture(which, *, multi=False):
    graph, stock, plain = hole_adjust_fixture()
    args = {**plain.parameters, 'hole_kind': which, 'head_diameter': 3.2,
            'head_depth':1.2, 'head_angle':90., 'modeled':False}
    if multi:
        plane = Feature.create('Centers plane', 'datum_plane', {'origin':[0.,0.,12.]})
        centers = Feature.create('Centers', 'planar_sketch', {'points': {'a':[-10.,-3.], 'b':[-10.,3.]},
                                  'entities': []}, plane.id)
        args.update(centers={'sketch_id':centers.id,'points':['a','b']}, offset_u=0.)
        operation = replace(plain, parameters=args)
        return FeatureGraph([stock, plane, centers, operation]), stock, operation
    operation = replace(plain, parameters=args)
    return FeatureGraph([stock, operation]), stock, operation


class OptimizedFeatureModeTest(unittest.TestCase):
    def test_native_operation_group_has_exact_same_geometry_as_identical_without_per_slot_solves(self):
        graph, _, boss, _, bore, _ = fixture()
        ordered_step = ordered(graph, (bore, boss), shift=10., quantity=3)
        ordinary = graph.inserting(len(graph.features), [ordered_step])
        optimized = mode(ordered_step, 'optimized')
        with patch('UI.model.optimized_feature_pattern._boolean', wraps=_boolean) as booleans:
            faster = graph.inserting(len(graph.features), [optimized])
        # Region review/location and support validation still occur. The
        # destination solids only need one Cut/Fuse per selected operation.
        operations = [call.args[0] for call in booleans.call_args_list]
        self.assertEqual(operations, [BRepAlgoAPI_Common, BRepAlgoAPI_Fuse,
                                      BRepAlgoAPI_Common, BRepAlgoAPI_Cut])
        a, neighbor = faster.latest_solid.solids()
        b = ordinary.latest_solid.solids()[0]
        self.assertAlmostEqual(a.volume, b.volume, places=7)
        self.assertAlmostEqual(_volume(_boolean(BRepAlgoAPI_Common, a, b)), a.volume, places=7)
        self.assertTrue(neighbor.is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(faster.body_names[optimized.id], ordinary.body_names[ordered_step.id])
        for x in (-12., -2., 8.):
            self.assertTrue(inside(a, x + 2.2, 0., 6.))
            self.assertFalse(inside(a, x, 0., 6.))
        self.assertTrue(inside(a, 3., 5., 3.))  # the intervening unselected notch was not stamped

    def test_incomplete_planar_contact_is_not_silently_run_as_identical(self):
        graph, _, seed = hole_adjust_fixture()
        item = mode(ordered(graph, (seed,), shift=20.), 'optimized')
        with self.assertRaisesRegex(RebuildError, 'complete planar contact'):
            graph.inserting(len(graph.features), [item])
        graph, _, boss, _, bore, _ = fixture()
        with self.assertRaisesRegex(RebuildError, 'overlaps the original'):
            item = mode(ordered(graph, (boss,bore), shift=2.), 'optimized')
            graph.inserting(len(graph.features), [item])

    def test_model_path_slot_is_associative_and_suppression_keeps_other_slots(self):
        graph, _, boss, _, bore, source = fixture()
        original = graph.latest_solid
        source_id = source.id
        index = next(i for i, edge in enumerate(original.edges())
                     if abs(edge.length - 34.) < 1.e-7 and abs(edge.tangent_at(.5).Y) > .9999)
        refs = spatial_path_reference(original, source_id, graph.body_names[source_id], [index])
        placement = {'layout':'path', MODEL_BODY_PATH:refs, 'count':3, 'reverse':False,
                     'path_distribution':'spacing', 'distance':7., BODY_PATTERN_OPTIONS:{}}
        feature = mode(ordered(graph, (boss,bore)), 'optimized', placement=placement)
        patterned = graph.inserting(len(graph.features), [feature])
        body = patterned.latest_solid.solids()[0]
        self.assertIn(source_id, feature_dependencies(feature))
        self.assertTrue(any(inside(body, -9.8, y, 7.) for y in (7.,-7.)))
        self.assertTrue(any(inside(body, -9.8, y, 7.) for y in (14.,-14.)))
        partial = replace(feature, parameters={ORDERED_FIELD: {**feature.parameters[ORDERED_FIELD],
                   'placement':{**placement,BODY_PATTERN_OPTIONS:{'suppressed_slots':['1']}}}})
        changed = patterned.replacing(partial)
        body = changed.latest_solid.solids()[0]
        self.assertFalse(any(inside(body, -9.8, y, 7.) for y in (7.,-7.)))
        self.assertTrue(any(inside(body, -9.8, y, 7.) for y in (14.,-14.)))

    def test_optimized_mode_archive_in_redo_and_forged_old_header(self):
        graph, _, boss, _, bore, _ = fixture()
        item = mode(ordered(graph, (boss,bore)), 'optimized')
        complete = graph.inserting(len(graph.features), [item])
        with TemporaryDirectory() as root:
            file = Path(root) / 'optimized.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo':[complete.to_data()]})
            with ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            payload = json.loads(files['manifest.json'])
            self.assertEqual(payload['version'],236)
            _,_,_,loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assertEqual(FeatureGraph.from_data(history['redo'][0]).to_data(), complete.to_data())
            payload['version']=235
            files['manifest.json']=json.dumps(payload)
            with ZipFile(file,'w') as archive:
                for name, blob in files.items():
                    archive.writestr(name,blob)
            with self.assertRaisesRegex(ValueError,'reviewed feature pattern compute'):
                load_snapshot(file)


class AdjustPlanarModeTest(unittest.TestCase):
    def test_rectangle_extrude_recomputes_to_same_sloped_face_in_each_position(self):
        source, stock, _ = hole_adjust_fixture()
        source = source.before(source.features[-1].id)
        graph, seed = extrude_for_adjust(source, stock)
        item = ordered(graph, (seed,), shift=20.)
        with self.assertRaisesRegex(RebuildError, 'whole cut'):
            graph.inserting(len(graph.features), [item])
        adjusted = mode(item, 'adjust', extended=True)
        built = graph.inserting(len(graph.features), [adjusted])
        self.assertAlmostEqual(source.latest_solid.volume - graph.latest_solid.volume, 4.*10., places=6)
        self.assertAlmostEqual(graph.latest_solid.volume - built.latest_solid.volume, 4.*6., places=6)
        for x in (-10.,10.):
            self.assertFalse(inside(built.latest_solid, x, 0., 9.))
            self.assertTrue(inside(built.latest_solid, x + 2.,0.,9.))
        encoded = FeatureGraph.from_data(built.to_data())
        self.assertAlmostEqual(encoded.latest_solid.volume, built.latest_solid.volume, places=6)

    def test_counterbore_and_countersink_retain_head_but_recalculate_bore(self):
        for kind in ('counterbore','countersink'):
            with self.subTest(kind=kind):
                graph, _, step = headed_fixture(kind)
                adjusted = mode(ordered(graph, (step,), shift=20.), 'adjust', extended=True)
                built = graph.inserting(len(graph.features), [adjusted])
                # Head geometry stays fixed, so volume change between the
                # shallow and deep cuts is exactly the change in bore length.
                old = graph.results[graph.features[0].id].volume - graph.latest_solid.volume
                new = graph.latest_solid.volume - built.latest_solid.volume
                self.assertAlmostEqual(old - new, 4.*math.pi, places=6)
                for x in (-10.,10.):
                    self.assertFalse(inside(built.latest_solid, x+1.25, 0., 11.9))
                    self.assertTrue(inside(built.latest_solid, x+1.25, 0., 9.))

    def test_mixed_ordered_profiles_and_reviewed_multiple_hole_centers(self):
        graph, _, hole = headed_fixture('simple', multi=True)
        graph, cut = extrude_for_adjust(graph, hole)
        pattern = mode(ordered(graph, (cut,hole), shift=20.), 'adjust', extended=True)
        changed = graph.inserting(len(graph.features), [pattern])
        self.assertAlmostEqual(graph.latest_solid.volume-changed.latest_solid.volume, 24. + 12.*math.pi, places=6)
        body = changed.latest_solid.solids()[0]
        for x in (-10.,10.):
            for y in (-3.,0.,3.):
                self.assertFalse(inside(body,x,y,9.))
            self.assertTrue(inside(body,x,5.,9.))
        self.assertIn(pattern.id, changed.with_suppression([hole.id], True).blocked)

    def test_extended_adjust_still_rejects_unsupported_feature_without_fallback(self):
        graph, _, boss, _, bore, _ = fixture()
        candidate = mode(ordered(graph,(boss,bore)), 'adjust', extended=True)
        with self.assertRaisesRegex(RebuildError, 'supports Hole or one-sided Extrude'):
            graph.inserting(len(graph.features), [candidate])
        with self.assertRaisesRegex(ValueError, 'valid bounded planar Adjust'):
            graph.inserting(len(graph.features), [mode(candidate,'identical',extended=True)])


def face_path_fixture():
    from UI.model.legacy_conversion import encode_body
    cap = cad.Box(50., 36., 8.).cut(cad.Cylinder(1.5, 12.).moved(cad.Pos(4., 0., 0.)))
    neighbor = cad.Box(7., 8., 4.).moved(cad.Pos(47., 2., 4.))
    source = Feature.create('Plate and guide', 'frozen_body', {'brep':encode_body(cad.Part([cap, neighbor]))})
    graph = FeatureGraph([source])
    return graph, source


def face_pattern_step(graph, source, path_fields, **options):
    from test_native_face_pattern import cylinder_faces
    baseline = graph.latest_solid
    pick = cylinder_faces(baseline, 4.)
    refs = [make_reference(source.id, baseline, 'face', index, graph.body_names[source.id], body_frame=True)
            for index in pick]
    return Feature.create('Face path', 'face_pattern', {'layout':'path', 'count':3, 'follow_path':False,
                          'path_distribution':'full_path','reverse_path':False, 'path_distance':0.,
                          'seed_faces':refs, 'seed_operation':'cut', 'seed_regions':1,
                          **path_fields, **options}, source.id)


class FacePathExtensionTest(unittest.TestCase):
    def test_native_model_edges_support_symmetric_stations_without_changing_neighbor(self):
        from UI.model.native_face_pattern import FACE_PATH_START, FACE_PATH_SYMMETRIC
        graph, source = face_path_fixture()
        shape = graph.latest_solid
        index = next(i for i,edge in enumerate(shape.edges())
                     if abs(edge.length - 36.) < 1.e-7 and abs(edge.tangent_at(.5).Y) > .9999)
        refs = spatial_path_reference(shape, source.id, graph.body_names[source.id], [index])
        seed = face_pattern_step(graph, source, {MODEL_BODY_PATH:refs}, path_distribution='spacing',
                                 path_distance=7., **{FACE_PATH_START:50., FACE_PATH_SYMMETRIC:True})
        full = graph.inserting(len(graph.features), [seed])
        body, neighbor = full.latest_solid.solids()
        self.assertTrue(neighbor.is_same(shape.solids()[1]))
        self.assertEqual(full.body_names[seed.id], graph.body_names[source.id])
        for y in (-7.,0.,7.):
            self.assertFalse(inside(body,4.,y,0.))
        self.assertTrue(inside(body,4.,13.,0.))
        trimmed = full.replacing(replace(seed, parameters={**seed.parameters,'suppressed_slots':['1']}))
        self.assertAlmostEqual(trimmed.latest_solid.volume - full.latest_solid.volume, 18.*math.pi, places=6)
        with TemporaryDirectory() as root:
            file = Path(root) / 'faces.fcad'
            save_snapshot(file, trimmed.latest_solid, [], [], feature_graph=trimmed)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],236)
            _,_,_,loaded = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(loaded.to_data(),trimmed.to_data())

    def test_complete_sketch_circle_rotates_local_cavity_with_no_copy_at_seed(self):
        from UI.model.body_pattern import CLOSED_BODY_PATH
        from UI.model.path_pattern import eligible_sketch_paths
        graph, source = face_path_fixture()
        plane = Feature.create('Circle plane','datum_plane',{})
        sketch = Feature.create('Closed guide','planar_sketch',{'points':{'c':[0.,0.]},
                                'entities':[{'type':'circle','center':'c','radius':4.}]}, plane.id)
        graph = graph.inserting(len(graph.features),[plane,sketch])
        _, refs, _ = next(eligible_sketch_paths(graph.features, graph.results, include_closed_circles=True))
        seed = face_pattern_step(graph, source, {'path':refs, CLOSED_BODY_PATH:True}, count=4, follow_path=True)
        complete = graph.inserting(len(graph.features),[seed])
        solid = complete.latest_solid.solids()[0]
        self.assertAlmostEqual(graph.latest_solid.volume - complete.latest_solid.volume, 54.*math.pi, places=6)
        for x,y in ((4.,0.), (0.,4.), (-4.,0.), (0.,-4.)):
            self.assertFalse(inside(solid,x,y,0.))
        self.assertTrue(inside(solid,0.,0.,0.))


class FeatureComputeViewportTest(unittest.TestCase):
    def test_optimized_mode_preview_commit_reopen_cancel_and_undo(self):
        from PySide6 import QtCore
        import test_rendered_measure as fixture_module
        fixture_module.RenderedMeasureTest.setUpClass()
        rendered = fixture_module.RenderedMeasureTest()
        rendered.setUp()
        self.addCleanup(rendered.doCleanups)
        self.addCleanup(rendered.close_active)
        owner, manager = rendered.layout, rendered.manager
        graph, _, boss, _, bore, _ = fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        original = manager.current_part
        self.assertTrue(owner.open_feature_pattern())
        panel = owner.active_operation_dialog
        self.assertTrue(panel.property('anchorUnderCube'))
        panel.calculation.setCurrentIndex(panel.calculation.findData('optimized'))
        for i in range(panel.operations.count()):
            item = panel.operations.item(i)
            item.setCheckState(QtCore.Qt.Checked if item.data(QtCore.Qt.UserRole) in (boss.id,bore.id)
                               else QtCore.Qt.Unchecked)
        panel.fields['x'].setValue(12.)
        panel.sizes['x'][0].setValue(3)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIs(manager.current_part, original)
        self.assertFalse(manager.graph_undo)
        self.assertIn('ordered_feature_pattern_preview', manager.plotter.actors)
        panel.accept()
        actual = manager.parametric_graph
        feature = actual.features[-1]
        self.assertEqual(feature.parameters[ORDERED_FIELD]['mode'],'optimized')
        self.assertEqual(len(manager.graph_undo),1)
        self.assertNotIn('ordered_feature_pattern_preview', manager.plotter.actors)
        editor = owner.edit_feature_settings(feature)
        self.assertEqual(editor.calculation.currentData(),'optimized')
        editor.calculation.setCurrentIndex(editor.calculation.findData('identical'))
        editor.refresh()
        self.assertTrue(editor.ok.isEnabled())
        self.assertAlmostEqual(manager.current_part.volume, editor.result_shape.volume, places=6)
        editor.reject()
        self.assertIs(manager.parametric_graph, actual)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())


class AdjustThroughAllTest(unittest.TestCase):
    def test_scoped_through_hole_recalculates_to_actual_local_stock_thickness(self):
        from UI.model.ordered_feature_pattern import NATIVE_ENDS
        _, stock, seed = hole_adjust_fixture()
        options = dict(seed.parameters)
        del options['depth_target']
        options['through_all'] = True
        through_step = replace(seed, parameters=options)
        graph = FeatureGraph([stock, through_step])
        pattern = mode(ordered(graph, (through_step,), shift=20.), 'adjust', **{ADJUST_STRATEGY:NATIVE_ENDS})
        built = graph.inserting(len(graph.features), [pattern])
        self.assertAlmostEqual(graph.latest_solid.volume - built.latest_solid.volume, 6.*math.pi, places=6)
        self.assertFalse(inside(built.latest_solid, 10., 0., 11.))
        self.assertTrue(inside(built.latest_solid, 12., 0., 11.))

    def test_directed_through_all_extrude_recalculates_from_profile(self):
        from UI.model.ordered_feature_pattern import NATIVE_ENDS
        graph, stock, seed = hole_adjust_fixture()
        graph = graph.before(seed.id)
        graph, to_plane = extrude_for_adjust(graph, stock)
        args = {**to_plane.parameters,'extent':'all','directional_all':True}
        del args['target']
        through_step = replace(to_plane, parameters=args)
        graph = graph.replacing(through_step)
        pattern = mode(ordered(graph, (through_step,), shift=20.), 'adjust', **{ADJUST_STRATEGY:NATIVE_ENDS})
        built = graph.inserting(len(graph.features), [pattern])
        self.assertAlmostEqual(graph.latest_solid.volume - built.latest_solid.volume, 24., places=6)
        self.assertFalse(inside(built.latest_solid, 10., 0., 11.))
        self.assertTrue(inside(built.latest_solid, 12., 0., 11.))
        roundtrip = FeatureGraph.from_data(built.to_data())
        self.assertEqual(roundtrip.body_names[pattern.id], built.body_names[pattern.id])

    def test_disconnected_material_along_one_cut_ray_does_not_pass_for_a_continuous_cut(self):
        from UI.model.adjusted_through_pattern import through_all_region
        low = cad.Box(20.,20.,2.).moved(cad.Pos(0.,0.,1.))
        high = cad.Box(20.,20.,2.).moved(cad.Pos(0.,0.,9.))
        bridge = cad.Box(2.,2.,10.).moved(cad.Pos(8.,0.,5.))
        body = low.fuse(high, bridge).solids()[0]
        self.assertTrue(body.is_valid)
        profile = cad.Face(cad.Wire(cad.Edge.make_circle(1., cad.Plane(origin=(0.,0.,10.)))))
        with self.assertRaisesRegex(ValueError,'continuous cut'):
            through_all_region(profile,cad.Vector(0,0,-1),body)
