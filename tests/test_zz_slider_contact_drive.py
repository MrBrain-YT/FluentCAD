"""Certified axial contact from the live pose, and a read-only viewport preview."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_component_contact import with_policy
from test_zz_assembly_motion import append_link, mechanism_fixture
from UI.main.contact_settings_dialog import open_contact_settings
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.panel_inputs import PanelInputs
from UI.main.slider_contact_drive import SliderContactDialog, open_slider_contact_drive
from UI.model.ActionManager import ActionManager
from UI.model.component_contact import AXIAL_CYLINDER_SOLVER, BOX_GROUP_SOLVER, PRIMITIVE_GROUP_SOLVER, active_contact_settings
from UI.model.component_graph import SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_FACE_CENTER, prepare_joint_face_center, prepare_joint_offset
from UI.model.rigid_joint import SLIDER_DRIVE_DISTANCE, prepare_slider_joint
from UI.model.slider_contact_drive import SliderContactDrive, offers_slider_contact_drive
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, tilt=(0., 0., 0.), initial=2., mode='all', sphere=False, cylinder=False, near=20.,
            selected=('Slide', 'Far stop')):
    features = []
    sizes = [
        ('Fixed', 'box', [4., 4., 4.], [0., 0., -10.]),
        ('Slide', 'cylinder' if cylinder else 'box', [2., 4.] if cylinder else [4., 4., 4.], [0., 0., 0.]),
        ('Far stop', 'box', [4., 4., 4.], [0., 0., 40.]),
        ('Near stop', 'sphere' if sphere else 'box', [2.] if sphere else [4., 4., 4.], [3. if sphere else 0., 0., near]),
    ]
    for name, kind, dimensions, position in sizes:
        features.append(Feature.create(name, 'primitive', dict(type=kind, dimensions=dimensions, position=position),
                                       features[-1].id if features else None))
    base = FeatureGraph(features)
    source = base.latest_solid_id
    names = base.body_names[source]
    owners = {}
    for name, body_id in zip((row[0] for row in sizes), names, strict=True):
        owner = Feature.create(name, 'component_create', new_component_parameters(name))
        assignment = Feature.create('Assign', 'component_assign', {'destination': owner.id, 'body_ids': [body_id]}, source)
        features.extend((owner, assignment))
        owners[name] = owner.id
    if any(tilt):
        features.append(Feature.create('Tilted frame', 'move',
            {'rotation': list(tilt), 'translation': [2., 4., 8.], 'body_targets': list(names)}, source))
    graph = FeatureGraph(features, previous=base)
    shape = graph.latest_solid
    z = cad.Plane(cad.Rot(*tilt)).z_dir
    frames = []
    for body in shape.solids()[:2]:
        end = max(body.faces(), key=lambda face: face.normal_at().dot(z))
        face_index = next(i for i, face in enumerate(shape.faces()) if face.is_same(end))
        source, arguments = prepare_joint_face_center(graph, face_index)
        step = Feature.create('Support axis', JOINT_FACE_CENTER, arguments, source)
        graph = graph.inserting(len(graph.features), [step])
        graph = prepare_joint_offset(graph, step.id, (0., 0., 0.), body_attached=True)
        frames.append(step.id)
    source, args = prepare_slider_joint(graph, frames[1], frames[0], distance=initial,
                                       limits={'minimum': -25., 'maximum': 70.})
    joint = Feature.create('Slider', SLIDER_JOINT_KIND, args, source)
    graph = graph.inserting(len(graph.features), [joint])
    if joint.id not in graph.results:
        raise AssertionError(graph.blocked)
    solver = AXIAL_CYLINDER_SOLVER if cylinder else PRIMITIVE_GROUP_SOLVER if sphere else BOX_GROUP_SOLVER
    pairs = [owners[key] for key in selected] if mode == 'sets' else []
    graph, policy = with_policy(graph, mode, pairs, solver=solver)
    return graph, joint, policy


class SliderContactDriveTest(TestCase):
    def test_tilted_slider_stops_at_nearest_obstacle_from_saved_pose_and_reopens(self):
        graph, joint, _ = fixture(tilt=(11., 24., -13.))
        plan = SliderContactDrive(graph, joint.id)
        self.assertEqual(plan.initial, 2.)
        review = plan.review(65.)
        self.assertEqual(review.blocker, 'Near stop')
        self.assertAlmostEqual(review.reached, 16. - 1.e-6, places=7)
        self.assertAlmostEqual(cad.Vector(review.displacement).length, 14. - 1.e-6, places=7)
        candidate = plan.capture(graph, review)
        for old, new in zip(graph.latest_solid.solids(), candidate.latest_solid.solids(), strict=True):
            self.assertTrue(old.wrapped.IsPartner(new.wrapped))
        self.assertEqual([new.id for old, new in zip(graph.features, candidate.features) if old != new], [joint.id])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'contact-slider.fcad'
            downgraded = Path(directory) / 'downgraded.fcad'
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            *_, reopened = load_snapshot(path, include_feature_graph=True)
            with ZipFile(path) as archive, ZipFile(downgraded, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 241)
                for entry in archive.namelist():
                    legacy.writestr(entry, json.dumps({**manifest, 'version': 215})
                                    if entry == 'manifest.json' else archive.read(entry))
            with self.assertRaisesRegex(ValueError, 'contact policy after assembly joint'):
                load_snapshot(downgraded, include_feature_graph=True)
            first = SliderContactDrive(reopened, joint.id)
            self.assertAlmostEqual(first.initial, review.reached)
            self.assertEqual(first.review(30.).blocker, 'Near stop')
            retreat = first.review(5.)
            self.assertIsNone(retreat.blocker)
            self.assertEqual(retreat.reached, 5.)

    def test_selected_contact_ignores_unselected_obstacle_and_checks_both_directions(self):
        graph, joint, _ = fixture(mode='sets')
        plan = SliderContactDrive(graph, joint.id)
        self.assertEqual(plan.review(31.).reached, 31.)
        self.assertEqual(plan.review(60.).blocker, 'Far stop')
        self.assertAlmostEqual(plan.review(60.).reached, 36. - 1.e-6)
        low, high = plan.range_review()
        self.assertEqual((low.reached, low.blocker), (-25., None))
        self.assertEqual(high.blocker, 'Far stop')
        graph, joint, _ = fixture()
        backward, forward = SliderContactDrive(graph, joint.id).range_review()
        self.assertEqual(forward.blocker, 'Near stop')
        self.assertEqual(backward.blocker, 'Fixed')
        self.assertAlmostEqual(backward.reached, -6. + 1.e-6)

    def test_sphere_policy_contact_and_invalid_positions_or_reviews(self):
        graph, joint, _ = fixture(sphere=True)
        plan = SliderContactDrive(graph, joint.id)
        hit = plan.review(51.)
        self.assertEqual(hit.blocker, 'Near stop')
        self.assertAlmostEqual(hit.reached, 18. - 3. ** .5 - 1.e-6)
        for value in (71., -26., True, float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'within its saved limits'):
                plan.review(value)
        with self.assertRaisesRegex(ValueError, 'did not match'):
            plan.capture(graph, replace(hit, reached=51.))
        with self.assertRaisesRegex(ValueError, 'assembly changed'):
            plan.capture(FeatureGraph.from_data(graph.to_data()), hit)
        self.assertIs(plan.capture(graph, plan.review(plan.initial)), graph)

    def test_cylindrical_slider_in_tilted_guide_stops_and_persists(self):
        graph, joint, _ = fixture(cylinder=True, tilt=(-13., 28., 19.))
        plan = SliderContactDrive(graph, joint.id)
        review = plan.review(65.)
        self.assertEqual(review.blocker, 'Near stop')
        self.assertAlmostEqual(review.reached, 16. - 1.e-6, places=7)
        candidate = plan.capture(graph, review)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'cylinder-slider.fcad')
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 242)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.feature_step(joint.id).parameters[SLIDER_DRIVE_DISTANCE], review.reached)

    def test_motion_link_is_not_treated_as_an_independent_contact_slider(self):
        graph, joints, *_ = mechanism_fixture()
        linked, _ = append_link(graph, joints[0], joints[2], (30., 5.))
        linked, _ = with_policy(linked, 'all', (), solver=BOX_GROUP_SOLVER)
        with self.assertRaisesRegex(ValueError, 'without Motion Links'):
            SliderContactDrive(linked, joints[2].id)

    def test_inactive_contact_unrelated_set_and_initial_overlap_are_refused(self):
        for graph, joint, _ in (fixture(mode='off'), fixture(mode='sets', selected=('Fixed', 'Far stop'))):
            self.assertFalse(offers_slider_contact_drive(graph, joint))
            with self.assertRaisesRegex(ValueError, 'Enable a contact set'):
                SliderContactDrive(graph, joint.id)
        graph, joint, _ = fixture(near=3.)
        with self.assertRaisesRegex(ValueError, 'already overlap'):
            SliderContactDrive(graph, joint.id).review(40.)

    def test_viewport_preview_cancel_stale_tab_and_atomic_capture(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, joint, _ = fixture()
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        window = QtWidgets.QWidget()
        self.addCleanup(self.close_widget, window)
        tabs = SimpleNamespace(current=object())
        owner = SimpleNamespace(window=window, action_manager=manager, documents=tabs,
                                _direct_model_allowed=lambda: True, report_status=Mock())
        actor = plotter.actors['main_part']

        def interact(_owner, dialog, *, accept=False, stale=False):
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertFalse(dialog.apply.isEnabled())
            dialog.position.setValue(60.)
            dialog.preview()
            self.assertIn('Near stop', dialog.readout.text())
            self.assertFalse(actor.GetVisibility())
            self.assertTrue(all(not obj.GetPickable() for obj in dialog.display.actors.values()))
            self.assertIs(manager.parametric_graph, graph)
            if stale:
                tabs.current = object()
                dialog.capture()
                self.assertIn('assembly changed', dialog.readout.text())
            elif accept:
                dialog.capture()
                return dialog.result()
            else:
                dialog.position.setValue(10.)
                self.assertFalse(dialog.apply.isEnabled())
            dialog.reject()
            return dialog.result()

        for stale in (False, True):
            with patch('UI.main.slider_contact_drive.run_viewport_tool',
                       side_effect=lambda *args: interact(*args, stale=stale)):
                self.assertFalse(open_slider_contact_drive(owner, joint.id))
            self.assertTrue(actor.GetVisibility())
            self.assertFalse(any(name.startswith('fluent_slider_contact_') for name in plotter.actors))
            self.assertIs(manager.parametric_graph, graph)
        with patch('UI.main.slider_contact_drive.run_viewport_tool', side_effect=lambda *args: interact(*args, accept=True)):
            self.assertTrue(open_slider_contact_drive(owner, joint.id))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertAlmostEqual(manager.parametric_graph.feature_step(joint.id).parameters[SLIDER_DRIVE_DISTANCE],
                               16. - 1.e-6)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.feature_step(joint.id).parameters[SLIDER_DRIVE_DISTANCE], 2.)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.parametric_graph.feature_step(joint.id).parameters[SLIDER_DRIVE_DISTANCE],
                               16. - 1.e-6)
        self.assertIsNotNone(app)

    def test_real_panel_edits_existing_set_then_reviews_range_without_moving_model(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, joint, _ = fixture(mode='sets')
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.document_units = 'in'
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
        issues = []

        def edit_set():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIs(dialog.parent(), owner.operation_content)
                self.assertFalse(owner.operation_panel.property('verticallyCentered'))
                find = dialog.findChild
                find(QtWidgets.QPushButton, 'componentContactLoad').click()
                name = find(QtWidgets.QLineEdit, 'componentContactName')
                self.assertEqual(name.text(), 'Pair')
                name.setText('Near stop only')
                choices = find(QtWidgets.QListWidget, 'componentContactMembers')
                for i in range(choices.count()):
                    item = choices.item(i)
                    checked = item.text() in ('Slide', 'Near stop')
                    item.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
                find(QtWidgets.QPushButton, 'componentContactUpdate').click()
                saved = find(QtWidgets.QListWidget, 'componentContactSets')
                self.assertEqual(saved.count(), 1)
                self.assertIn('Near stop only', saved.item(0).text())
                self.assertIs(manager.parametric_graph, graph)
                find(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
                if dialog.result() != QtWidgets.QDialog.Accepted:
                    raise AssertionError('The edited policy was not accepted.')
            except Exception as error:
                issues.append(error)
                dialog.reject()

        QtCore.QTimer.singleShot(0, edit_set)
        self.assertTrue(open_contact_settings(owner), (issues, owner.report_status.call_args))
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(issues)
        updated = manager.parametric_graph
        browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        menu = browser._object_menu(browser.object_rows[('joint', joint.id)])
        picked = next(action for action in menu.actions() if action.objectName() == 'browserSliderContactDrive')
        self.assertTrue(picked.isEnabled())
        sent = []
        browser.object_command_requested.connect(lambda *args: sent.append(args))
        picked.trigger()
        self.assertEqual(sent, [('joint_contact_drive', ('joint', joint.id))])
        self.assertIs(manager.current_part, graph.latest_solid)
        _, policy = active_contact_settings(updated.features, updated.results)
        self.assertEqual([row.name for row in policy.sets], ['Near stop only'])
        self.assertEqual(len(manager.graph_undo), 1)

        def review_range():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, SliderContactDialog)
                self.assertIs(dialog.parent(), owner.operation_content)
                self.assertFalse(owner.operation_panel.property('verticallyCentered'))
                self.assertIn('in', dialog.position.suffix())
                dialog.findChild(QtWidgets.QPushButton, 'sliderContactReviewRange').click()
                self.assertIn('Joint limit', dialog.range_readout.text())
                self.assertIn('Near stop', dialog.range_readout.text())
                self.assertIsNone(dialog.display.source)
                dialog.position.setValue(dialog.position.maximum())
                self.assertEqual(dialog.requested_position(), 70.)
                dialog.findChild(QtWidgets.QPushButton, 'sliderContactPreview').click()
                self.assertIn('Near stop', dialog.readout.text())
                self.assertTrue(dialog.apply.isEnabled())
                self.assertIs(manager.parametric_graph, updated)
            except Exception as error:
                issues.append(error)
            finally:
                dialog.reject()

        QtCore.QTimer.singleShot(0, review_range)
        self.assertFalse(open_slider_contact_drive(owner, joint.id))
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(issues)
        self.assertTrue(owner.operation_panel.isHidden())
        self.assertTrue(plotter.actors['main_part'].GetVisibility())
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertIsNotNone(app)

    @staticmethod
    def close_widget(widget):
        for dialog in widget.findChildren(QtWidgets.QDialog):
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.DeferredDelete)
