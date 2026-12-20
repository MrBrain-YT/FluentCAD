"""Exact assembly mechanics, multi-pair round trips, and read-only viewport playback."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.assembly_animation import AssemblyAnimationDialog, AssemblyPlayback
from UI.main.content import LayoutManager
from UI.main.panel_inputs import PanelInputs
from UI.main.linked_joint_animation import LinkedJointAnimationDialog
from UI.main.model_browser import ModelBrowser
from UI.main.motion_link_dialog import MotionLinkDialog
from UI.model.ActionManager import ActionManager
from UI.model.assembly_animation import AssemblyMotion
from UI.model.component_contact import CONTACT_SETTINGS_KIND
from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_CIRCLE_CENTER, prepare_joint_circle_center, prepare_joint_offset
from UI.model.linked_joint_animation import LinkedJointMotion
from UI.model.motion_link import prepare_scalar_link, read_motion_link, scalar_coordinate
from UI.model.rigid_joint import (
    MOTION_LINK_KIND, SHARED_STATIONARY, drive_revolute_joint, drive_slider_joint, prepare_revolute_joint,
    prepare_slider_joint,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def mechanism_fixture(*, common_stationary=False):
    # Four moving components, each with a native round pin AND an off-axis
    # payload. The payload reveals hinge motion even when the pin is symmetric.
    items = []
    kinds = REVOLUTE_JOINT_KIND, REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, SLIDER_JOINT_KIND
    for i, kind in enumerate(kinds):
        x, y = 31. * i, 3. * (i % 2)
        lift = 5. if kind == REVOLUTE_JOINT_KIND else 11.
        for suffix, primitive, size, pos in (
                ('base', 'cylinder', [5., 6.], [x, y, 0.]),
                ('pin', 'cylinder', [2., 4.], [x, y, lift]),
                ('payload', 'box', [3., 4., 7.], [x+8., y+5., lift-3.])):
            items.append(Feature.create(f'{i} {suffix}', 'primitive',
                                        dict(type=primitive, dimensions=size, position=pos),
                                        items[-1].id if items else None))
    base = items[-1].id
    baseline = FeatureGraph(items)
    names = baseline.body_names[base]
    for i in range(len(kinds)):
        name = f'Carrier {i}'
        component = Feature.create(name, 'component_create', new_component_parameters(name))
        items += [component, Feature.create('Assign carrier', 'component_assign',
                  dict(body_ids=list(names[3*i+1:3*i+3]), destination=component.id), base)]
    if common_stationary:
        fixture = Feature.create('Stationary frame', 'component_create', new_component_parameters('Stationary frame'))
        items += [fixture, Feature.create('Assign common supports', 'component_assign',
                  dict(body_ids=list(names[::3]), destination=fixture.id), base)]
    items.append(Feature.create('Angled machine', 'move',
                 dict(rotation=[23., -19., 28.], translation=[-4., 7., 13.], body_targets=list(names)), base))
    graph = FeatureGraph(items, previous=baseline)
    body = graph.latest_solid
    edges = body.edges()
    origins = []
    for i in range(len(kinds)):
        first, second = body.solids()[3*i:3*i+2]
        pair = min(((a, b) for a in first.edges() if a.geom_type == cad.GeomType.CIRCLE
                    for b in second.edges() if b.geom_type == cad.GeomType.CIRCLE),
                   key=lambda ab: (ab[0].arc_center - ab[1].arc_center).length)
        for rim in pair:
            edge = next(k for k, item in enumerate(edges) if item.is_same(rim))
            source, args = prepare_joint_circle_center(graph, edge)
            origins.append(Feature.create(f'Axis {len(origins)}', JOINT_CIRCLE_CENTER, args, source))
    graph = graph.inserting(len(graph.features), origins)
    for origin in origins:
        graph = prepare_joint_offset(graph, origin.id, (0., 0., 0.), body_attached=True)
    without = graph
    contact = Feature.create('Contact mode', CONTACT_SETTINGS_KIND, {'mode': 'all', 'sets': []})
    with_contact = graph.inserting(len(graph.features), [contact])
    joints, prefixes = [], [graph]
    for i, kind in enumerate(kinds):
        fixed, mover = (item.id for item in origins[2*i:2*i+2])
        args = (dict(angle=10. + i*5., limits={'minimum': -50., 'maximum': 70.}) if i < 2 else
                dict(distance=1. + i, limits={'minimum': -5., 'maximum': 12.}))
        prepare = prepare_revolute_joint if i < 2 else prepare_slider_joint
        source, parameters = prepare(graph, mover, fixed, **args)
        joint = Feature.create(f'{"Hinge" if i < 2 else "Rail"} {i+1}', kind, parameters, source)
        graph = graph.inserting(len(graph.features), [joint])
        joints.append(joint)
        prefixes.append(graph)
        if joint.id not in graph.results:
            raise AssertionError(graph.blocked)
    contact_graph = with_contact.inserting(len(with_contact.features), joints)
    return graph, tuple(joints), tuple(prefixes), without, contact_graph


def append_link(graph, first, second, ratio, reverse=False):
    link = prepare_scalar_link(graph, first.id, second.id, *ratio, reverse)
    record = Feature.create('Motion Link', MOTION_LINK_KIND, link.parameters())
    ready = graph.inserting(len(graph.features), [record])
    if record.id not in ready.results:
        raise AssertionError(ready.blocked)
    return ready, record


def poses(graph, joints):
    return tuple(graph.feature_step(step.id).parameters[scalar_coordinate(step.kind)] for step in joints)


def pose_drive(graph, joint, value):
    func = drive_slider_joint if joint.kind == SLIDER_JOINT_KIND else drive_revolute_joint
    return func(graph, joint.id, value)


def rewrite_version(path, version):
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(entries['manifest.json'])
    prior = manifest['version']
    manifest['version'] = version
    entries['manifest.json'] = json.dumps(manifest)
    with ZipFile(path, 'w') as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return prior


class ParallelAssemblyTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.base, cls.joints, cls.prefixes, cls.without, cls.with_contact = mechanism_fixture()
        single, first = append_link(cls.base, *cls.joints[:2], (20., 10.), True)
        cls.first = first
        cls.graph, cls.second = append_link(single, *cls.joints[2:], (2., 3.))
        cls.single = single

    def close_widget(self, widget):
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.DeferredDelete)

    def test_two_revolutes_and_two_sliders_drive_bidirectionally_and_independently(self):
        a,b,c,d = self.joints
        self.assertIs(self.graph.latest_solid, self.base.latest_solid)
        self.assertEqual(poses(self.graph,self.joints), (10., 15., 3., 4.))
        first = pose_drive(self.graph, b, 5.)
        self.assertEqual(poses(first,self.joints), (30., 5., 3., 4.))
        second = pose_drive(first, c, 5.)
        self.assertEqual(poses(second,self.joints), (30., 5., 5., 7.))
        for index, (old, new) in enumerate(zip(self.graph.latest_solid.solids(), second.latest_solid.solids(), strict=True)):
            if index % 3 == 0:
                self.assertTrue(old.is_same(new))
            else:
                self.assertTrue(old.wrapped.IsPartner(new.wrapped))
        third = pose_drive(second, d, 10.)
        self.assertEqual(poses(third,self.joints), (30., 5., 7., 10.))
        caught = pose_drive(third, a, -10.)
        self.assertEqual(poses(caught,self.joints), (-10., 25., 7., 10.))
        before = caught.to_data()
        with self.assertRaisesRegex(ValueError, 'linked Revolute'):
            pose_drive(caught, b, 65.)
        with self.assertRaisesRegex(ValueError, 'linked Slider'):
            pose_drive(caught, c, 10.)
        self.assertEqual(caught.to_data(), before)

    def test_mixed_pair_endpoint_order_produces_the_legacy_shape(self):
        a,b,c,d = self.joints
        link = prepare_scalar_link(self.base,c.id,a.id,2.,90.,True)
        self.assertEqual(link.endpoints, (a.id,c.id))
        self.assertEqual(link.ratio_units, (90.,2.))
        self.assertIn('revolute',link.parameters())
        linked,record = append_link(self.base,c,a,(2.,90.),True)
        self.assertIn(record.id,linked.results)
        self.assertEqual(poses(pose_drive(linked,c,4.),self.joints),(-35.,15.,4.,4.))

    def test_duplicate_link_is_refused_even_when_suppressed_or_in_raw_graph(self):
        muted = self.graph.with_suppression([self.first.id],True)
        a,b,c,d = self.joints
        with self.assertRaisesRegex(ValueError, 'only one Motion Link'):
            prepare_scalar_link(muted,a.id,d.id,1.,1.)
        with self.assertRaisesRegex(ValueError, 'two distinct'):
            prepare_scalar_link(self.base,a.id,a.id,1.,1.)
        malicious = Feature.create('Second reference to same joint',MOTION_LINK_KIND,self.first.parameters)
        with self.assertRaisesRegex(ValueError, 'only one Motion Link'):
            muted.inserting(len(muted.features),[malicious])
        with self.assertRaisesRegex(ValueError, 'later step'):
            self.base.inserting(len(self.without.features),[self.first])
        deletion = [item.id for item in self.graph.deletion_order(a.id)]
        self.assertEqual(deletion,[a.id,self.first.id])
        candidate = self.graph.without_features(self.graph.deletion_order(a.id))
        self.assertIn(self.second.id,candidate.results)
        self.assertNotIn(self.first.id,candidate.results)

    def test_malformed_same_type_payload_fields_and_witness_are_rejected(self):
        args = self.first.parameters
        changes = (
            {'ratio_units':[1.,0.]}, {'ratio_units':[1.,float('nan')]},
            {'baselines':[1.,False]}, {'ratio_units':[1.,361.]},
            {'ratio_units':(10.,20.)}, {'first':args['second']},
            {'reverse':1}, {'other':'ignored?'}, {'joint_kind':'not_a_joint'},
        )
        for alteration in changes:
            with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                read_motion_link({**args,**alteration})
        with self.assertRaisesRegex(ValueError, 'saved types'):
            self.graph.replacing(replace(self.first,parameters={**args, 'joint_kind':SLIDER_JOINT_KIND}))

    def test_phase_animation_preserves_all_brep_transforms_and_limits(self):
        plan = AssemblyMotion(self.graph)
        self.assertEqual(plan.groups,((1,2),(4,5),(7,8),(10,11)))
        self.assertEqual(plan.default_drivers,(0,0))
        source = self.graph.latest_solid.solids()
        for drivers in ((0,1),(1,0),(None,1),(0,None)):
            for elapsed in (0., .41, 3.6):
                matrix, values = plan.frame(elapsed,drivers)
                desired = self.graph
                for index, driver in enumerate(drivers):
                    if driver is not None:
                        desired = pose_drive(desired,self.joints[2*index+driver],values[index][driver])
                    else:
                        self.assertEqual(values[index],plan.initial[index])
                for group, move in zip(plan.groups,matrix,strict=True):
                    for body in group:
                        actual = source[body].moved(move)
                        expected = desired.latest_solid.solids()[body]
                        self.assertLess((actual.center()-expected.center()).length,1.e-7)
                        self.assertAlmostEqual(actual.volume,expected.volume,places=7)

    def test_limits_hold_one_pair_and_leave_other_pairs_available(self):
        a,b = self.joints[:2]
        constrained = drive_revolute_joint(self.graph,a.id,10.,limits={'minimum':10.,'maximum':10.})
        plan = AssemblyMotion(constrained)
        self.assertEqual(plan.default_drivers,(None,0))
        self.assertFalse(plan.drivers(plan.mechanisms[0]))
        with self.assertRaisesRegex(ValueError,'no shared motion range'):
            LinkedJointMotion(constrained,self.first.id)

    def test_suppression_breaks_motion_then_rebases_without_moving(self):
        a,b,c,d = self.joints
        muted = self.graph.with_suppression([self.first.id],True)
        moved = pose_drive(muted,a,20.)
        self.assertEqual(poses(moved,self.joints),(20.,15.,3.,4.))
        self.assertIn(self.second.id,moved.results)
        with self.assertRaisesRegex(ValueError,'do not agree'):
            moved.with_suppression([self.first.id],False)
        panel = MotionLinkDialog(moved,'mm',editing=moved.feature_step(self.first.id))
        self.addCleanup(self.close_widget,panel)
        self.assertTrue(panel.accept_button.isEnabled())
        self.assertIs(panel.candidate.latest_solid,moved.latest_solid)
        self.assertTrue(panel.candidate.feature_step(self.first.id).suppressed)
        reactivated = panel.candidate.with_suppression([self.first.id],False)
        self.assertEqual(reactivated.results[self.first.id].baselines,(20.,15.))
        self.assertEqual(poses(pose_drive(reactivated,b,10.),self.joints),(30.,10.,3.,4.))

    def test_unavailable_link_fails_closed_in_model_animation(self):
        suppressed = self.graph.with_suppression([self.joints[0].id],True)
        with self.assertRaisesRegex(ValueError,'active solved Motion Link'):
            AssemblyMotion(suppressed)
        standalone = AssemblyMotion(self.base)
        self.assertEqual(len(standalone.mechanisms),4)
        self.assertTrue(all(mech.link is None for mech in standalone.mechanisms))
        with self.assertRaisesRegex(ValueError,'contacts'):
            AssemblyMotion(self.with_contact)

    def test_pairs_can_share_a_stationary_component_without_moving_any_of_its_bodies(self):
        base, joints, _, _, _ = mechanism_fixture(common_stationary=True)
        a, b, c, d = joints
        self.assertNotIn(SHARED_STATIONARY, a.parameters)
        self.assertIs(b.parameters[SHARED_STATIONARY], True)
        self.assertIs(c.parameters[SHARED_STATIONARY], True)
        self.assertIs(d.parameters[SHARED_STATIONARY], True)
        linked, _ = append_link(base, a, d, (45., 2.))
        driven = pose_drive(linked, a, 55.)
        self.assertEqual(poses(driven, joints), (55., 15., 3., 6.))
        self.assertEqual(len(AssemblyMotion(driven).mechanisms), 3)
        for i in range(0, 12, 3):
            self.assertTrue(base.latest_solid.solids()[i].is_same(driven.latest_solid.solids()[i]))
        legacy = driven.replacing(replace(b, parameters={
            key: value for key, value in b.parameters.items() if key != SHARED_STATIONARY
        }))
        self.assertIn(b.id, legacy.blocked)
        self.assertNotIn(linked.features[-1].id, legacy.results)

    def test_a_moving_component_cannot_be_a_support_even_with_shared_stationary_marker(self):
        a, b = self.joints[:2]
        prefix = self.prefixes[2]
        parameters = {**b.parameters, 'stationary': a.parameters['moving'], SHARED_STATIONARY: True}
        with self.assertRaisesRegex(ValueError, 'disjoint Revolute or Slider'):
            prefix.replacing(replace(b, parameters=parameters))
        with self.assertRaisesRegex(ValueError, 'Only one revolute joint'):
            prepare_revolute_joint(self.prefixes[1], b.parameters['moving'], a.parameters['moving'])
        bad_marker = {**b.parameters, SHARED_STATIONARY: False}
        with self.assertRaisesRegex(ValueError, 'only supports one drive angle'):
            from UI.model.rigid_joint import revolute_arguments
            revolute_arguments(bad_marker)

    def test_version_gate_checks_current_undone_and_redone_graphs(self):
        single = self.prefixes[1]
        cases = ((self.base,{}),(self.graph,{}),(single,{'undo':[self.graph.to_data()], 'redo':[]}),
                 (single,{'undo':[], 'redo':[self.graph.to_data()]}))
        with TemporaryDirectory() as folder:
            for index,(graph,history) in enumerate(cases):
                with self.subTest(index=index):
                    target = Path(folder)/'motion.fcad'
                    save_snapshot(target,graph.latest_solid,[],[],feature_graph=graph,
                                  graph_history=history or None)
                    loaded = load_snapshot(target,include_feature_graph=True)[-1]
                    self.assertEqual(loaded.to_data(),graph.to_data())
                    self.assertEqual(rewrite_version(target,236),237)
                    with self.assertRaisesRegex(ValueError,'same-type scalar joint archive'):
                        load_snapshot(target)

    def test_dialog_can_select_either_type_and_filters_reserved_endpoints(self):
        dialog = MotionLinkDialog(self.base,'in')
        self.addCleanup(self.close_widget,dialog)
        self.assertEqual(dialog.first.count(),4)
        self.assertEqual(dialog.second.count(),4)
        self.assertTrue(dialog.accept_button.isEnabled())
        self.assertTrue(dialog.property('anchorUnderCube'))
        c,d=self.joints[2:]
        dialog.first.setCurrentIndex(dialog.first.findData(c.id))
        dialog.second.setCurrentIndex(dialog.second.findData(d.id))
        dialog.first_ratio.setValue(.125)
        dialog.second_ratio.setValue(.25)
        dialog.reverse.setChecked(True)
        self.assertIn('-0.25 in',dialog.review.text())
        link = dialog.candidate.results[dialog.candidate.features[-1].id]
        np.testing.assert_allclose(link.ratio_units,[3.175,6.35])
        self.assertTrue(link.reverse)
        limited = MotionLinkDialog(self.single,'mm')
        self.addCleanup(self.close_widget,limited)
        self.assertEqual(limited.first.count(),2)
        self.assertEqual(limited.second.count(),2)
        self.assertEqual({limited.first.itemData(i) for i in range(2)},{c.id,d.id})
        self.assertNotEqual(limited.first.currentData(),limited.second.currentData())
        limited.first.setCurrentIndex(limited.first.findData(limited.second.currentData()))
        self.assertNotEqual(limited.first.currentData(),limited.second.currentData())

    def viewport(self):
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(self.graph,reset_history=True)
        return scene,manager

    def test_playback_reuses_all_display_groups_and_restores_state_on_model_change(self):
        scene,manager = self.viewport()
        clock=[4.]
        playback=AssemblyPlayback(manager,self.graph,clock=lambda:clock[0])
        self.addCleanup(playback.stop)
        self.addCleanup(lambda: QtCore.QCoreApplication.sendPostedEvents(playback,QtCore.QEvent.DeferredDelete))
        manager.project_selection.select([('body',1)])
        old = manager.current_part
        current = scene.actors['main_part']
        with patch.object(FeatureGraph,'_build',side_effect=AssertionError('frame recomputed CAD')):
            self.assertTrue(playback.play())
            actors=playback.preview.actors.copy()
            self.assertEqual(set(actors),{'group_0','group_1','group_2','group_3','stationary'})
            self.assertFalse(current.GetVisibility())
            clock[0]+=1.37
            playback.timer.timeout.emit()
            for key,actor in actors.items():
                self.assertIs(actor,playback.preview.actors[key])
                self.assertFalse(actor.GetPickable())
        next_graph=pose_drive(self.graph,self.joints[0],26.)
        manager.install_parametric_graph(next_graph,preserve_camera=True)
        playback.timer.timeout.emit()
        self.assertFalse(playback.timer.isActive())
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertIsNot(old,manager.current_part)
        self.assertFalse(any(name.startswith('fluent_assembly_playback_') for name in scene.actors))

    def test_dialog_switches_driver_or_hold_and_stop_is_read_only(self):
        scene,manager=self.viewport()
        manager.document_units='in'
        dialog=AssemblyAnimationDialog(manager,self.graph)
        self.addCleanup(self.close_widget,dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertEqual(len(dialog.selectors),2)
        self.assertIn('in',dialog.readouts[1].text())
        dialog.selectors[0].setCurrentIndex(dialog.selectors[0].findData(1))
        dialog.selectors[1].setCurrentIndex(0)
        self.assertEqual(dialog.playback.drivers,(1,None))
        self.assertTrue(dialog.play())
        self.assertTrue(all(not combo.isEnabled() for combo in dialog.selectors))
        self.assertTrue(dialog.stop_button.isEnabled())
        dialog.reject()
        self.assertFalse(manager.interaction_locked)
        self.assertIs(manager.parametric_graph,self.graph)
        self.assertFalse(manager.graph_undo or manager.graph_redo)
        self.assertTrue(scene.actors['main_part'].GetVisibility())

    def test_real_operation_panel_hosts_model_playback_and_link_review(self):
        scene, manager = self.viewport()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.close_widget, owner.window)
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_panel.hide()
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_title.setCheckable(True)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.operation_scroll = QtWidgets.QScrollArea(owner.operation_panel)
        owner.sync_cube_navigation = Mock()
        owner.report_status = Mock()
        owner.panel_inputs = PanelInputs(owner)
        seen = []

        def interact():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIs(dialog.parent(), owner.operation_content)
                self.assertFalse(owner.operation_panel.property('verticallyCentered'))
                if isinstance(dialog, AssemblyAnimationDialog):
                    self.assertTrue(dialog.play())
                    self.assertTrue(manager.interaction_locked)
                elif isinstance(dialog, MotionLinkDialog):
                    self.assertTrue(dialog.accept_button.isEnabled())
                    dialog.reverse.setChecked(not dialog.reverse.isChecked())
                    self.assertIsNot(dialog.candidate, self.graph)
                seen.append(type(dialog))
            except Exception as exc:
                seen.append(exc)
            finally:
                dialog.reject()

        QtCore.QTimer.singleShot(0, interact)
        self.assertTrue(owner.animate_assembly())
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        QtCore.QTimer.singleShot(0, interact)
        self.assertFalse(owner.open_motion_link(self.first.id))
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertEqual(seen, [AssemblyAnimationDialog, MotionLinkDialog])
        self.assertTrue(owner.operation_panel.isHidden())
        self.assertFalse(manager.interaction_locked)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(manager.graph_undo or manager.graph_redo)

    def test_browser_and_linked_view_keep_both_slider_units_and_joint_names(self):
        scene,manager=self.viewport()
        manager.document_units='in'
        browser=ModelBrowser()
        self.addCleanup(self.close_widget,browser)
        browser.refresh(manager)
        row=browser.object_rows[('motion_link',self.second.id)]
        self.assertEqual(row.toolTip(0).count(' in'),2)
        dialog=LinkedJointAnimationDialog(manager,self.graph,self.second.id)
        self.addCleanup(self.close_widget,dialog)
        self.assertIn(self.joints[2].name,dialog.driver.itemText(0))
        self.assertIn('in',dialog.pose.text())
        self.assertNotIn('°',dialog.pose.text())
        self.assertTrue(dialog.property('anchorUnderCube'))
