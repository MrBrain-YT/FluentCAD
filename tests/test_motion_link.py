"""One real scalar linkage between disjoint solved hinge and slider bodies."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.motion_link_dialog import MotionLinkDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_CIRCLE_CENTER, live_joint_frame, prepare_joint_circle_center, prepare_joint_offset
from UI.model.motion_link import prepare_motion_link
from UI.model.rigid_joint import (
    MOTION_LINK_KIND, REVOLUTE_DRIVE_ANGLE, SLIDER_DRIVE_DISTANCE, drive_revolute_joint, drive_slider_joint,
    prepare_revolute_joint, prepare_slider_joint,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def assembly():
    items = []
    for name, kind, size, pos in (
        ('Hinge base', 'cylinder', [6., 6.], [0., 0., 0.]),
        ('Hinge pin', 'cylinder', [3., 4.], [0., 0., 5.]),
        ('Hinge payload', 'box', [3., 4., 5.], [10., 9., 7.]),
        ('Slide base', 'cylinder', [6., 6.], [50., 4., 0.]),
        ('Slide rod', 'cylinder', [2., 4.], [50., 4., 10.]),
        ('Slide payload', 'box', [4., 3., 7.], [60., 10., 5.]),
        ('Unrelated', 'box', [5., 3., 4.], [82., -10., 9.]),
    ):
        items.append(Feature.create(name, 'primitive', {'type': kind, 'dimensions': size, 'position': pos},
                                    items[-1].id if items else None))
    solid = items[-1].id
    baseline = FeatureGraph(items)
    names = baseline.body_names[solid]
    for label, members in (('Hinge mover', names[1:3]), ('Slide mover', names[4:6])):
        component = Feature.create(label, 'component_create', new_component_parameters(label))
        items += [component, Feature.create('Assign ' + label, 'component_assign',
                                           {'body_ids': list(members), 'destination': component.id}, solid)]
    items.append(Feature.create('Tilted assembly', 'move', {
        'rotation': [17., -32., 41.], 'translation': [4., -8., 13.], 'body_targets': list(names),
    }, solid))
    graph = FeatureGraph(items, previous=baseline)
    body = graph.latest_solid
    origins = []
    for i, j in ((0, 1), (3, 4)):
        first, second = body.solids()[i], body.solids()[j]
        a, b = min(((p, q) for p in first.edges() if p.geom_type == cad.GeomType.CIRCLE
                    for q in second.edges() if q.geom_type == cad.GeomType.CIRCLE),
                   key=lambda pair: (pair[0].arc_center - pair[1].arc_center).length)
        for edge in (a, b):
            index = next(k for k, item in enumerate(body.edges()) if item.is_same(edge))
            source, args = prepare_joint_circle_center(graph, index)
            origins.append(Feature.create(f'Axis {len(origins)}', JOINT_CIRCLE_CENTER, args, source))
    graph = graph.inserting(len(graph.features), origins)
    for origin in origins:
        graph = prepare_joint_offset(graph, origin.id, (0., 0., 0.), body_attached=True)
    hf, hm, sf, sm = [item.id for item in origins]
    source, args = prepare_revolute_joint(graph, hm, hf, angle=15., limits={'minimum': -180., 'maximum': 240.})
    hinge = Feature.create('Test Hinge', REVOLUTE_JOINT_KIND, args, source)
    graph = graph.inserting(len(graph.features), [hinge])
    source, args = prepare_slider_joint(graph, sm, sf, distance=2., limits={'minimum': -3., 'maximum': 5.})
    slide = Feature.create('Test Slide', SLIDER_JOINT_KIND, args, source)
    graph = graph.inserting(len(graph.features), [slide])
    if hinge.id not in graph.results or slide.id not in graph.results:
        raise AssertionError(graph.blocked)
    return graph, hinge, slide, hm, sm


def link_for(graph, hinge, slide):
    link = prepare_motion_link(graph, hinge.id, slide.id, 90., 3., True)
    record = Feature.create('Motion Link', MOTION_LINK_KIND, link.parameters())
    ready = graph.inserting(len(graph.features), (record,))
    return ready, record


class MotionLinkTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_bidirectional_relation_exact_positions_and_atomic_limit_rejection(self):
        pair, hinge, slide, hm, sm = assembly()
        linked, record = link_for(pair, hinge, slide)
        self.assertIs(pair.latest_solid, linked.latest_solid)
        angle = drive_revolute_joint(linked, hinge.id, 105.)
        self.assertAlmostEqual(angle.feature_step(slide.id).parameters[SLIDER_DRIVE_DISTANCE], -1.)
        self.assertAlmostEqual((live_joint_frame(angle, sm).origin - live_joint_frame(linked, sm).origin).length, 3.)
        self.assertAlmostEqual((live_joint_frame(angle, hm).origin - live_joint_frame(linked, hm).origin).length, 0.)
        new = drive_slider_joint(angle, slide.id, 5.)
        self.assertAlmostEqual(new.feature_step(hinge.id).parameters[REVOLUTE_DRIVE_ANGLE], -75.)
        self.assertIn(record.id, new.results)
        for i in (0, 3, 6):
            self.assertTrue(new.latest_solid.solids()[i].is_same(pair.latest_solid.solids()[i]))
        for i in (1, 2, 4, 5):
            self.assertTrue(new.latest_solid.solids()[i].wrapped.IsPartner(pair.latest_solid.solids()[i].wrapped))
        self.assertGreater((new.latest_solid.solids()[2].center() - pair.latest_solid.solids()[2].center()).length, 1.)
        stable = new.to_data()
        with self.assertRaisesRegex(ValueError, 'linked Slider'):
            drive_revolute_joint(new, hinge.id, 210.)
        self.assertEqual(stable, new.to_data())
        with self.assertRaisesRegex(ValueError, 'linked Revolute'):
            tighter = drive_revolute_joint(new, hinge.id, -75., limits={'minimum': -80., 'maximum': -50.})
            drive_slider_joint(tighter, slide.id, -1.)
        # Same hinge pose can be given narrower limits without moving either side.
        self.assertEqual(new.feature_step(hinge.id).parameters[REVOLUTE_DRIVE_ANGLE], -75.)

    def test_suppression_resume_and_exact_schema_validation(self):
        pair, hinge, slide, *_ = assembly()
        linked, record = link_for(pair, hinge, slide)
        frozen = linked.with_suppression([record.id], True)
        moved = drive_revolute_joint(frozen, hinge.id, 45.)
        self.assertEqual(moved.feature_step(slide.id).parameters[SLIDER_DRIVE_DISTANCE], 2.)
        with self.assertRaisesRegex(ValueError, 'do not agree'):
            moved.with_suppression([record.id], False)
        rebased = MotionLinkDialog(moved, 'mm', editing=moved.feature_step(record.id))
        self.addCleanup(rebased.deleteLater)
        self.assertTrue(rebased.accept_button.isEnabled())
        self.assertTrue(rebased.candidate.feature_step(record.id).suppressed)
        reactivated = rebased.candidate.with_suppression([record.id], False)
        self.assertEqual(reactivated.results[record.id].angle_origin, 45.)
        self.assertEqual(reactivated.results[record.id].distance_origin, 2.)
        missing = linked.with_suppression([slide.id], True)
        self.assertIn(record.id, missing.blocked)
        with self.assertRaisesRegex(ValueError, 'Restore both'):
            drive_revolute_joint(missing, hinge.id, 24.)
        with self.assertRaisesRegex(ValueError, 'positive nonzero'):
            prepare_motion_link(pair, hinge.id, slide.id, 0., 10.)
        with TemporaryDirectory() as folder:
            for graph in (pair, linked):
                path = Path(folder) / 'Motion.fcad'
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                              graph_history={'undo': [pair.to_data()], 'redo': []})
                with ZipFile(path) as archive:
                    entries = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(entries['manifest.json'])
                self.assertEqual(manifest['version'], 72)
                self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), graph.to_data())
                manifest['version'] = 71
                entries['manifest.json'] = json.dumps(manifest)
                with ZipFile(path, 'w') as archive:
                    for key, content in entries.items():
                        archive.writestr(key, content)
                with self.assertRaisesRegex(ValueError, 'Motion Link or dual scalar'):
                    load_snapshot(path)

    def test_real_review_dialog_uses_inches_and_commits_one_undo_without_moving(self):
        pair, hinge, slide, *_ = assembly()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(scene)
        owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(owner.model_browser)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        manager.document_units = 'in'
        owner.model_browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: owner.model_browser.refresh(manager)
        manager.install_parametric_graph(pair, reset_history=True)
        seen = []

        def accept(dialog):
            self.assertIsInstance(dialog, MotionLinkDialog)
            dialog.angle.setValue(90.)
            dialog.distance.setValue(.125)
            dialog.reverse.setChecked(True)
            seen.append(dialog.accept_button.isEnabled())
            self.assertIn('-0.125 in', dialog.review.text())
            self.assertIs(dialog.candidate.latest_solid, pair.latest_solid)
            dialog.accept()
            return QtWidgets.QDialog.Accepted

        with patch.object(MotionLinkDialog, 'exec', accept):
            self.assertTrue(owner.open_motion_link())
        self.assertEqual(seen, [True])
        self.assertIs(manager.current_part, pair.latest_solid)
        self.assertEqual(len(manager.graph_undo), 1)
        link = manager.parametric_graph.features[-1]
        entry = owner.model_browser.object_rows[('motion_link', link.id)]
        self.assertIs(entry.parent(), owner.model_browser.motion_link_group)
        self.assertFalse(entry.isHidden())
        self.assertAlmostEqual(manager.parametric_graph.results[link.id].pitch, -3.175 / 90.)
        prev = manager.parametric_graph
        manager.install_parametric_graph(drive_revolute_joint(prev, hinge.id, 105.), preserve_camera=True)
        np.testing.assert_allclose(manager.parametric_graph.feature_step(slide.id).parameters[SLIDER_DRIVE_DISTANCE], -1.175)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), prev.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), pair.to_data())
