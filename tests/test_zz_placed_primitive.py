"""Exact primitive placement, review and no-silent-retarget guarantees."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.placed_primitive_dialog import PlacedPrimitiveDialog
from UI.main.placed_primitive_dialog import open_placed_primitive, primitive_choices
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.model_dimension_links import ALIASES
from UI.model.model_parameter_fields import model_parameter_fields
from UI.model.placed_primitive import (
    PLACED_PRIMITIVE_KIND, capture_face_support, construct_tool, plan_placed_primitive,
    rebuild_placed_primitive, resolve_primitive_frame, validate_primitive_options,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_parts_list import host_viewport_forms
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_sheet_base_flange import archive_version


def options(kind='box', dimensions=None, *, support=None, **other):
    return {'type': kind, 'dimensions': dimensions or [8., 12., 5.], 'seat': True,
            'roll': 0., 'flip': False, 'support': support or {'mode': 'origin', 'plane': 'XY'},
            'position': [0., 0., 0.], 'operation': 'new_body', **other}


def evaluate(value, _dimension):
    return float(value)


def tool(args, results=None, names=None):
    return construct_tool(args, results or {}, names or {}, evaluate)


def placed_feature(graph, args, title='Placed stock'):
    seed = Feature.create(title, PLACED_PRIMITIVE_KIND, {})
    plan = plan_placed_primitive(graph, seed, args)
    return plan.candidate, plan.feature, plan.witness


def shape(kind='box', dims=None, name='Stock', **other):
    return Feature.create(name, 'primitive', {'type': kind, 'dimensions': dims or [20., 20., 20.], **other})


def planar_index(body, direction):
    return next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.PLANE
                and face.normal_at().dot(cad.Vector(direction)) > 1. - 1.e-8)


def xyz(value):
    return tuple(value)


class PlacedPrimitiveKernelTest(unittest.TestCase):
    def test_named_frame_local_translation_flip_roll_and_base_seat(self):
        plane = cad.Plane((12., -7., 4.), x_dir=(0., 0., 1.), z_dir=(0., 1., 0.))
        body, frame, _ = tool(options(support={'mode': 'datum', 'feature_id': 'named'}, position=[3., 4., 5.],
                                      flip=True, roll=90.), {'named': plane})
        expected = plane.origin + plane.x_dir*3. - plane.y_dir*4. - plane.z_dir*5.
        np.testing.assert_allclose(xyz(frame.origin), xyz(expected), atol=1.e-8)
        np.testing.assert_allclose(xyz(frame.x_dir), xyz(-plane.y_dir), atol=1.e-8)
        np.testing.assert_allclose(xyz(frame.z_dir), xyz(-plane.z_dir), atol=1.e-8)
        local = frame.to_local_coords(body)
        bounding = local.bounding_box()
        np.testing.assert_allclose(xyz(bounding.min), [-4, -6, 0], atol=1.e-6)
        np.testing.assert_allclose(xyz(bounding.max), [4, 6, 5], atol=1.e-6)
        self.assertAlmostEqual(body.volume, 480.)

    def test_center_and_seat_conventions_keep_legacy_extents_on_root(self):
        for kind, dims, expected in (('box', [8., 12., 5.], 2.5), ('cylinder', [5., 12.], 6.),
                                      ('cone', [5., 2., 12.], 6.), ('sphere', [7.], 7.),
                                      ('torus', [11., 3.], 3.)):
            with self.subTest(kind=kind):
                centered, *_ = tool(options(kind, dims, seat=False))
                seated, *_ = tool(options(kind, dims))
                self.assertAlmostEqual(centered.bounding_box().min.Z, -expected, delta=1.e-6)
                self.assertAlmostEqual(seated.bounding_box().min.Z, 0., delta=1.e-6)
                self.assertAlmostEqual(seated.volume, centered.volume)

    def test_cylinder_sector_rotates_start_without_moving_translation(self):
        body, frame, _ = tool(options('cylinder', [8., 7.], position=[10., 20., 4.], sweep=90., start_angle=90.))
        native = BRepAdaptor_Surface(next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER).wrapped)
        self.assertAlmostEqual(native.LastUParameter()-native.FirstUParameter(), math.pi/2.)
        lo, hi = body.bounding_box().min, body.bounding_box().max
        np.testing.assert_allclose(xyz(frame.origin), [10., 20., 4.], atol=1.e-6)
        np.testing.assert_allclose(xyz(lo), [2., 20., 4.], atol=1.e-6)
        np.testing.assert_allclose(xyz(hi), [10., 28., 11.], atol=1.e-6)
        self.assertAlmostEqual(body.volume, math.pi*8**2*7./4.)

    def test_sphere_band_uses_independent_hemisphere_limits_and_azimuth(self):
        body, _, _ = tool(options('sphere', [10.], lower_angle=15., upper_angle=55., sweep=120.))
        z0, z1 = [10.*math.sin(math.radians(a)) for a in (15.,55.)]
        box = body.bounding_box()
        self.assertAlmostEqual(box.min.Z, 0., delta=1.e-6)
        self.assertAlmostEqual(box.max.Z, z1-z0, delta=1.e-6)
        self.assertAlmostEqual(body.volume, math.pi*(100*(z1-z0)-(z1**3-z0**3)/3)/3)
        self.assertEqual(sum(face.geom_type == cad.GeomType.SPHERE for face in body.faces()), 1)

    def test_tube_chord_cut_is_bounded_across_angular_seam(self):
        a, b = 315., 430.
        body, _, _ = tool(options('torus', [24., 6.], lower_angle=a, upper_angle=b, sweep=155., start_angle=-20.))
        native = next(face for face in body.faces() if face.geom_type == cad.GeomType.TORUS)
        adaptor = BRepAdaptor_Surface(native.wrapped)
        self.assertAlmostEqual(adaptor.Torus().MajorRadius(), 24.)
        self.assertAlmostEqual(adaptor.Torus().MinorRadius(), 6.)
        self.assertAlmostEqual(adaptor.LastUParameter()-adaptor.FirstUParameter(), math.radians(155.))
        self.assertAlmostEqual(adaptor.LastVParameter()-adaptor.FirstVParameter(), math.radians(b-a))
        self.assertAlmostEqual(body.bounding_box().min.Z, 0., delta=2.e-6)
        self.assertEqual(len(body.faces()), 4)

    def test_circular_meridian_is_exactly_closed_by_straight_chord(self):
        cut, *_ = tool(options('torus', [12., 4.], lower_angle=0., upper_angle=180.))
        full, *_ = tool(options('torus', [12., 4.]))
        self.assertAlmostEqual(cut.volume, full.volume/2., places=5)
        tilted, *_ = tool(options('torus', [12., 4.], lower_angle=80., upper_angle=100.))
        self.assertLess(tilted.bounding_box().size.Z, .1)
        self.assertAlmostEqual(tilted.bounding_box().min.Z, 0., delta=1.e-6)

    def test_nonorthogonal_datum_x_descriptor_does_not_distort_toroidal_volume(self):
        tilted = cad.Plane((2.,0.,13.), x_dir=(0.,1.,0.), z_dir=(.48,.2,1.))
        source = options('torus',[18.,5.],lower_angle=315.,upper_angle=540.,sweep=278.,roll=36.)
        root, _, _ = tool(source)
        body, frame, _ = tool({**source,'support':{'mode':'datum','feature_id':'tilted'}},{'tilted':tilted})
        self.assertAlmostEqual(body.volume,root.volume,places=6)
        self.assertAlmostEqual(frame.x_dir.dot(frame.z_dir),0.,places=10)
        self.assertAlmostEqual(frame.to_local_coords(body).bounding_box().min.Z,0.,delta=2.e-6)

    def test_cone_apex_at_base_and_equal_radii_are_supported(self):
        apex, *_ = tool(options('cone', [0., 7., 12.], sweep=90.))
        self.assertAlmostEqual(apex.volume, math.pi * 49 * 12 / 12)
        same, *_ = tool(options('cone', [5., 5., 12.]))
        self.assertAlmostEqual(same.volume, math.pi * 25 * 12.)
        self.assertTrue(any(face.geom_type == cad.GeomType.CYLINDER for face in same.faces()))

    def test_validation_rejects_mode_mix_and_degenerate_limits(self):
        bad = (options(sweep=120.), options('torus', [6., 6.]),
               options('sphere', [3.], lower_angle=45., upper_angle=10.),
               options('cylinder', [2., 1.], sweep=359.99999), options('cone', [0., 0., 2.]),
               options('torus', [9., 2.], lower_angle=350., upper_angle=720.),
               options(operation='cut'), options(target_body='not-selected'),
               options('sphere', [2.], position=[float('nan'), 0, 0]))
        for args in bad:
            with self.subTest(args=args), self.assertRaises(ValueError):
                tool(args)

    def test_boolean_changes_only_named_target_preserving_order_and_lineage(self):
        first = cad.Box(20.,20.,20.).solid()
        unrelated = cad.Box(5.,6.,7.).solid().moved(cad.Pos(35,0,0))
        stock = cad.Part([first, unrelated])
        for operation, position, expected in (('cut', [0.,0.,8.], 8000.-2*8*12), ('join', [0.,0.,8.], 8000.+3*8*12),
                                               ('intersect',[0.,0.,8.],2*8*12)):
            with self.subTest(operation=operation):
                args = options(operation=operation, target_body='A', position=position)
                result = rebuild_placed_primitive('P',args,stock,('A','B'),{},{},evaluate)
                self.assertEqual(result.body_names, ('A','B'))
                self.assertTrue(result.result.solids()[1].is_same(unrelated))
                self.assertAlmostEqual(result.result.solids()[0].volume, expected, places=6)
                self.assertAlmostEqual(result.overlap, 2*8*12, places=6)
        self.assertAlmostEqual(first.volume, 8000.)

    def test_empty_wrong_duplicate_or_split_target_refused(self):
        stock = cad.Part([cad.Box(20.,20.,20.).solid(), cad.Box(4.,4.,4.).solid().moved(cad.Pos(45,0,0))])
        for args, names, clue in (
            (options(operation='cut', target_body='A', position=[0,0,60]), ('A','B'), 'overlap'),
            (options(operation='cut', target_body='x'), ('A','B'), 'identity'),
            (options(operation='join', target_body='A'), ('A','A'), 'identities'),
            (options(operation='cut', target_body='A', dimensions=[40.,40.,1.], position=[0,0,0]), ('A','B'), 'split'),
            (options(operation='cut', target_body='A', dimensions=[40.,40.,60.], position=[0,0,-30]), ('A','B'), 'empty'),
        ):
            with self.subTest(clue=clue), self.assertRaisesRegex(ValueError, clue):
                rebuild_placed_primitive('P', args, stock, names, {}, {}, evaluate)


class PlacedPrimitiveGraphTest(unittest.TestCase):
    def test_face_frame_tracks_body_pose_without_retarget_to_neighbor(self):
        first = cad.Solid.make_box(10.,8.,6.)
        second = cad.Solid.make_box(10.,8.,6.).moved(cad.Pos(20, 0, 0))
        solid = cad.Part([first, second])
        index = planar_index(solid, (0,0,1))
        support = capture_face_support('stock', solid, index, ('first', 'second'))
        self.assertIs(support['face']['body_frame'], True)
        self.assertIs(support['face']['track_survivors'], False)
        old = resolve_primitive_frame(support, {'stock':solid}, {'stock':('first','second')})
        pose = cad.Pos(4., -6., 9.) * cad.Rot(0., 55., 22.)
        changed = cad.Part([second, first.moved(pose)])
        new = resolve_primitive_frame(support, {'stock':changed}, {'stock':('second','first')})
        predicted = (pose * cad.Location(xyz(old.origin))).position
        np.testing.assert_allclose(xyz(new.origin), xyz(predicted), atol=1.e-7)
        self.assertGreater(new.z_dir.dot(cad.Plane(pose).z_dir), 1-1.e-8)
        with self.assertRaisesRegex(ValueError, 'identity'):
            resolve_primitive_frame(support, {'stock':cad.Part([second])}, {'stock':('second',)})

    def test_named_support_rebuild_and_blocking_when_support_suppressed(self):
        datum = Feature.create('Tilted plane', 'datum_plane', {'origin': [2.,5.,7.], 'normal': [0.,1.,0.]})
        original = FeatureGraph([datum], {'height': '5 mm'})
        options_native = options('cylinder', [3., 'height'], support={'mode': 'datum','feature_id':datum.id})
        graph, feature, old = placed_feature(original, options_native)
        self.assertEqual(feature_dependencies(feature), {datum.id})
        self.assertAlmostEqual(old.tool.volume, math.pi*45.)
        self.assertEqual(graph.body_names[feature.id], (f'body:{feature.id}',))
        graph.set_parameters({'height': '8 mm'})
        self.assertAlmostEqual(graph.latest_solid.volume, math.pi*72.)
        changed = graph.replacing(replace(datum, parameters={'origin':[5.,7.,3.], 'normal':[0.,0.,1.]}))
        self.assertAlmostEqual(changed.latest_solid.bounding_box().min.Z, 3.)
        down = graph.replacing(replace(datum, suppressed=True))
        self.assertIn(feature.id, down.blocked)
        self.assertNotIn(feature.id, down.results)

    def test_future_support_refused_on_edit_without_destroying_previous_graph(self):
        datum = Feature.create('root plane', 'datum_plane', {})
        base_graph, feature, _ = placed_feature(FeatureGraph([datum]), options())
        later = Feature.create('later plane', 'datum_plane', {'origin':[0,0,5]})
        graph = base_graph.inserting(len(base_graph.features), [later])
        with self.assertRaisesRegex(ValueError, 'earlier'):
            plan_placed_primitive(graph, feature, options(support={'mode':'datum', 'feature_id':later.id}), editing=True)
        self.assertEqual(graph.body_names[feature.id], (f'body:{feature.id}',))

    def test_parametric_boolean_keeps_target_id_and_edits_dimensions(self):
        base = shape()
        neighbor = shape(dims=[4.,4.,4.],position=[45.,0.,0.])
        graph = FeatureGraph([base, replace(neighbor,input_id=base.id)], {'cut_depth':'5 mm'})
        names = graph.body_names[neighbor.id]
        setup = options(dimensions=[8.,8.,'cut_depth'], position=[0,0,8], operation='cut', target_body=names[0])
        attached, feature, proof = placed_feature(graph, setup, 'Placed cut')
        self.assertEqual(attached.body_names[feature.id], names)
        self.assertEqual(attached.reviewed_touched[feature.id], (names[0],))
        self.assertAlmostEqual(proof.changed_shape.volume, 8000-128.)
        self.assertTrue(attached.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        altered = plan_placed_primitive(attached, feature, {**setup,'position':[0,0,6]}, editing=True)
        self.assertEqual(altered.feature.id, feature.id)
        self.assertAlmostEqual(altered.witness.changed_shape.volume, 8000-256.)
        self.assertEqual(altered.candidate.body_names[feature.id], names)
        self.assertAlmostEqual(attached.latest_solid.solids()[0].volume,8000-128.)

    def test_native_timeline_and_context_edit_open_the_same_editor(self):
        datum = Feature.create('Plane', 'datum_plane', {})
        graph, feature, _ = placed_feature(FeatureGraph([datum]), options())
        owner = LayoutManager.__new__(LayoutManager)
        owner.open_placed_primitive = Mock(return_value=True)
        runner = owner.timeline_feature_editor(feature, graph)
        self.assertIsNotNone(runner)
        runner()
        owner.open_placed_primitive.assert_called_once_with(editing=feature)
        owner.open_placed_primitive.reset_mock()
        self.assertTrue(owner.edit_feature_settings(feature))
        owner.open_placed_primitive.assert_called_once_with(editing=feature)

    def test_can_link_existing_model_dimension_without_changing_prior_id(self):
        base = shape(dims=[20.,20.,20.])
        base = replace(base, parameters={**base.parameters, ALIASES:{'dimensions:0':'d0'}})
        graph = FeatureGraph([base])
        config = options('cylinder', ['d0 / 4', 'd0 / 2'], position=[0.,0.,20.])
        candidate, feature, result = placed_feature(graph, config)
        self.assertAlmostEqual(result.tool.volume, math.pi*25.*10.)
        self.assertIn(base.id, feature_dependencies(feature))
        self.assertEqual({f.label for f in model_parameter_fields(feature)},
                         {'Radius','Height','Position U','Position V','Position W','Frame roll'})

    def test_archive_267_is_required_even_for_redo_only_no_schema_bump_for_legacy(self):
        root = FeatureGraph([shape()])
        graph, feature, _ = placed_feature(root, options('sphere',[5.], position=[0,0,10], lower_angle=-25, upper_angle=60))
        with TemporaryDirectory() as directory:
            directory = Path(directory)
            old, good, bad, history = (directory/f'{x}.fcad' for x in ('old','good','bad','history'))
            save_snapshot(old, root.latest_solid, [], [], feature_graph=root)
            self.assertLess(archive_version(old), 267)
            save_snapshot(good, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(good), 267)
            opened = load_snapshot(good, include_feature_graph=True)[-1]
            self.assertEqual(opened.features[-1].id, feature.id)
            self.assertEqual(opened.body_names[feature.id], graph.body_names[feature.id])
            save_snapshot(history, root.latest_solid, [], [], feature_graph=root,
                          graph_history={'undo':[], 'redo':[graph.to_data()]})
            self.assertEqual(archive_version(history), 267)
            with ZipFile(history) as source, ZipFile(bad, 'w') as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        manifest['version'] = 266
                        data = json.dumps(manifest).encode()
                    target.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'placed primitive archive'):
                load_snapshot(bad, include_feature_graph=True)


class HostedPlacementFixture:
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def owner(self, graph=None):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        host_viewport_forms(owner)
        owner.plotter = pv.Plotter(off_screen=True, window_size=(620, 460))
        owner.action_manager = ActionManager(owner.plotter)
        owner.action_manager.status_callback = Mock()
        owner.action_manager.timeline_callback = Mock()
        owner.report_status = Mock()
        owner.documents = SimpleNamespace(current=object())
        self.addCleanup(owner.plotter.close)
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        if graph is not None:
            owner.action_manager.install_parametric_graph(graph, record=False)
        return owner

    def open(self, owner, callback, **options):
        seen = []
        errors = []
        timer = QtCore.QTimer(owner.window)
        timer.setInterval(5)
        timer.setSingleShot(True)

        def interact():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, PlacedPrimitiveDialog)
                self.assertTrue(dialog.property('anchorUnderCube'))
                self.assertTrue(owner.action_manager.interaction_locked)
                self.assertFalse(dialog.isWindow())
                seen.append(dialog)
                callback(dialog)
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        timer.timeout.connect(interact)
        timer.start()
        result = open_placed_primitive(owner, **options)
        self.assertTrue(seen or errors)
        if errors:
            raise errors[0]
        return result


class PlacedPrimitiveUITest(HostedPlacementFixture, unittest.TestCase):
    def test_cancel_then_apply_root_placement_and_one_undo(self):
        owner = self.owner()
        manager = owner.action_manager

        def interact(dialog, accept):
            self.assertIsNone(manager.parametric_graph)
            self.assertTrue(dialog.confirm.isEnabled())
            self.assertTrue(dialog.preview_actors)
            self.assertFalse(any(actor.GetPickable() for actor in dialog.preview_actors))
            self.assertFalse(any(actor.GetUseBounds() for actor in dialog.preview_actors))
            dialog.kind.setCurrentIndex(dialog.kind.findData('cylinder'))
            dialog.sweep.setValue(135.)
            dialog.roll.setValue(90.)
            self.assertTrue(dialog.refresh())
            expected = math.pi*7.**2*12.*135./360.
            self.assertAlmostEqual(dialog.proposal.witness.tool.volume, expected)
            (dialog.accept if accept else dialog.reject)()

        self.assertFalse(self.open(owner, lambda dialog: interact(dialog, False)))
        self.assertIsNone(manager.parametric_graph)
        self.assertFalse(any(name.startswith('placed-primitive-') for name in owner.plotter.actors))
        self.assertTrue(self.open(owner, lambda dialog: interact(dialog, True)))
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.parametric_graph.features)
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].kind, PLACED_PRIMITIVE_KIND)

    def test_pick_face_and_point_tracks_exact_stock_and_preserves_cancel(self):
        base = shape()
        graph = FeatureGraph([base])
        owner = self.owner(graph)
        top = planar_index(graph.latest_solid,(0.,0.,1.))
        options_catalog, _ = primitive_choices(graph, (), str)
        self.assertTrue(any(row.key == ('face', base.id, top) for row in options_catalog))

        def select(dialog):
            dialog.toggle_pick('support')
            actor = dialog.pick_actor
            self.assertTrue(actor.GetPickable())
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertTrue(dialog.select_picked_face(top, (3., -4., 10.)))
            self.assertIsNone(dialog.pick_actor)
            self.assertFalse(owner.plotter.renderer.HasViewProp(actor))
            args = dialog.arguments()
            self.assertEqual(args['support']['mode'], 'face')
            np.testing.assert_allclose(args['position'], [3., -4., 0.], atol=1.e-8)
            np.testing.assert_allclose(xyz(dialog.proposal.witness.frame.origin), [3., -4., 10.], atol=1.e-7)
            dialog.reject()

        self.assertFalse(self.open(owner, select))
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertTrue(owner.plotter.actors['main_part'].GetVisibility())
        self.assertIsNone(owner.action_manager.operation_scene_click)

    def test_select_explicit_boolean_target_and_edit_keeps_body_identity(self):
        base = shape()
        neighbor = replace(shape(dims=[6,6,6],position=[35,0,0]),input_id=base.id)
        graph = FeatureGraph([base,neighbor])
        owner = self.owner(graph)
        actor = owner.plotter.actors['main_part']
        selected = planar_index(graph.latest_solid,(0.,0.,1.))

        def create(dialog):
            dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
            dialog.position[2].setValue(8.)
            # Default box exceeds stock face in X; narrow it to make a small cut.
            dialog.dimension_fields['box'][0].setValue(8.)
            dialog.dimension_fields['box'][1].setValue(12.)
            dialog.toggle_pick('target')
            self.assertFalse(actor.GetVisibility())
            self.assertTrue(dialog.select_picked_face(selected))
            self.assertTrue(actor.GetVisibility())
            self.assertEqual(dialog.proposal.witness.changed_body,graph.body_names[neighbor.id][0])
            dialog.accept()

        self.assertTrue(self.open(owner,create))
        manager = owner.action_manager
        feature = manager.parametric_graph.features[-1]
        previous = manager.parametric_graph.body_names[feature.id]
        volume = manager.current_part.solids()[0].volume

        def revise(dialog):
            self.assertFalse(dialog.kind.isEnabled())
            self.assertEqual(dialog.feature.id,feature.id)
            dialog.position[2].setValue(6.)
            self.assertTrue(dialog.refresh(), dialog.readout.text())
            dialog.confirm.click()

        self.assertTrue(self.open(owner,revise,editing=feature))
        self.assertEqual(manager.parametric_graph.features[-1].id,feature.id)
        self.assertEqual(manager.parametric_graph.body_names[feature.id],previous)
        self.assertLess(manager.current_part.solids()[0].volume,volume)
        self.assertTrue(manager.current_part.solids()[1].is_same(graph.latest_solid.solids()[1]))

    def test_stale_document_never_applies_the_previous_preview(self):
        owner = self.owner()

        def stale(dialog):
            owner.documents.current = object()
            dialog.accept()
            self.assertIsNone(dialog.proposal)
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertIn('changed',dialog.readout.text())
            dialog.reject()

        self.assertFalse(self.open(owner,stale))
        self.assertIsNone(owner.action_manager.parametric_graph)

    def test_preview_attach_failure_removes_owned_props_without_changing_stock(self):
        owner = self.owner(FeatureGraph([shape()]))
        graph = owner.action_manager.parametric_graph
        stock = owner.plotter.actors['main_part']

        def try_edit(dialog):
            original = owner.plotter.add_actor

            def fail_after_attach(actor, *args, **kwargs):
                original(actor, *args, **kwargs)
                if kwargs.get('name', '').endswith('-tool'):
                    raise RuntimeError('simulated texture/renderer error')

            dialog.position[2].setValue(25.)
            with patch.object(owner.plotter, 'add_actor', side_effect=fail_after_attach):
                self.assertFalse(dialog.refresh())
            self.assertFalse(dialog.preview_actors)
            self.assertFalse(any(key.startswith('placed-primitive-') for key in owner.plotter.actors))
            self.assertIs(owner.plotter.actors['main_part'],stock)
            self.assertTrue(stock.GetVisibility())
            self.assertIs(owner.action_manager.parametric_graph,graph)
            dialog.reject()

        self.assertFalse(self.open(owner,try_edit))

    def test_pending_expression_is_validated_not_replaced_with_old_value(self):
        owner = self.owner()

        def edit(dialog):
            field = dialog.dimension_fields['box'][0]
            field.lineEdit().setText('2 *')
            self.assertFalse(dialog.refresh())
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertFalse(dialog.preview_actors)
            field.lineEdit().setText('1 in + 2 mm')
            self.assertTrue(dialog.refresh())
            self.assertEqual(dialog.arguments()['dimensions'][0], '1 in + 2 mm')
            self.assertAlmostEqual(dialog.proposal.witness.tool.bounding_box().size.X, 27.4)
            dialog.reject()

        self.assertFalse(self.open(owner,edit))


class PlacementHeightLimitTest(unittest.TestCase):
    def test_position_roll_width_and_height_stop_follow_independent_stations(self):
        baseline = Feature.create('Horizontal start', 'datum_plane', {'origin':[0,0,'base']})
        end = Feature.create('Limits', 'datum_plane', {'origin':[0,0,'end'],'normal':[0,0,-1]})
        original = FeatureGraph([baseline,end], {'base':'3 mm','end':'17 mm','gap':'2 mm'})
        initial = options('cone', [8.,4.,3.], support={'mode':'datum','feature_id':baseline.id},
                          extent_support={'mode':'datum','feature_id':end.id},end_clearance='gap',position=[1.,2.,1.])
        graph, feature, _ = placed_feature(original, initial)
        self.assertEqual(feature_dependencies(feature), {baseline.id,end.id})
        box = graph.latest_solid.bounding_box()
        self.assertAlmostEqual(box.min.Z,4.)
        self.assertAlmostEqual(box.max.Z,15.)
        self.assertNotIn('Height', [field.label for field in model_parameter_fields(feature)])
        self.assertIn('End clearance', [field.label for field in model_parameter_fields(feature)])
        graph.set_parameters({'base':'2 mm','end':'21 mm','gap':'1 mm'})
        rebuilt = graph.latest_solid.bounding_box()
        self.assertAlmostEqual(rebuilt.min.Z,3.)
        self.assertAlmostEqual(rebuilt.max.Z,20.)
        previous = graph.to_data()
        with self.assertRaisesRegex(ValueError,'ahead'):
            graph.set_parameters({'base':'2 mm','end':'1 mm','gap':'1 mm'})
        self.assertEqual(graph.to_data(),previous)

    def test_limit_rejects_wrong_shape_tilt_or_nonseated_mode(self):
        n = {'mode':'datum','feature_id':'tilted'}
        p = cad.Plane((0,0,12), z_dir=(0,1,1))
        with self.assertRaisesRegex(ValueError,'parallel'):
            tool(options(extent_support=n),{'tilted':p})
        with self.assertRaisesRegex(ValueError,'seated'):
            tool(options(extent_support=n,seat=False),{'tilted':p})
        with self.assertRaisesRegex(ValueError,'box, cylinder or cone'):
            tool(options('torus',[8,3],extent_support=n),{'tilted':p})

    def test_plane_limited_geometry_seats_on_reversed_support(self):
        floor = {'mode':'datum','feature_id':'ceiling'}
        end = {'mode':'datum','feature_id':'lower'}
        args = options('cylinder',[4.,1.],support=floor,extent_support=end, end_clearance=2., flip=True)
        result, _, _ = tool(args, {'ceiling':cad.Plane((0,0,15)), 'lower':cad.Plane((0,0,3))})
        self.assertAlmostEqual(result.bounding_box().min.Z,5.)
        self.assertAlmostEqual(result.bounding_box().max.Z,15.)
        self.assertAlmostEqual(result.volume, math.pi*16.*10.)


class PlacementHeightLimitUITest(HostedPlacementFixture, unittest.TestCase):
    def test_toggle_limit_select_named_plane_and_keep_single_history_step(self):
        datum = Feature.create('Stop plane', 'datum_plane', {'origin':[0.,0.,24.]})
        graph = FeatureGraph([datum])
        owner = self.owner(graph)

        def edit(dialog):
            dialog.extent.setChecked(True)
            index = next(i for i in range(dialog.terminal.count()) if dialog.terminal.itemData(i) == ('datum',datum.id))
            dialog.terminal.setCurrentIndex(index)
            dialog.clearance.setValue(3.)
            self.assertTrue(dialog.refresh(),dialog.readout.text())
            self.assertFalse(dialog.seat.isEnabled())
            self.assertTrue(dialog.seat.isChecked())
            self.assertAlmostEqual(dialog.proposal.witness.tool.bounding_box().max.Z, 21.)
            dialog.accept()

        self.assertTrue(self.open(owner,edit))
        manager = owner.action_manager
        self.assertEqual(len(manager.parametric_graph.features),2)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertAlmostEqual(manager.current_part.bounding_box().max.Z,21.)
