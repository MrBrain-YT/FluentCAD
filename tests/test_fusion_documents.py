"""Exercise the actual sidebar, tabs and snapshot codec using an in-memory Fusion Team."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.model import fusion_documents, fusion_oauth, fusion_vault
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable
from UI.model.fusion_team import Entry, Project, Version
from UI.model.snapshot import load_snapshot, save_snapshot


_BUILD = Path(__file__).resolve().parents[1] / 'build'


def block(width):
    return FeatureGraph([Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [width, 8, 6]})])


class CloudDocumentTest(TestCase):
    def setUp(self):
        from test_project_data_panel import ProjectDataPanelTest
        fixture = ProjectDataPanelTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.app, self.owner, self.root = fixture.app, fixture.owner, fixture.directory
        owner = self.owner
        self.docs = owner.documents
        manager = owner.action_manager
        owner.document_state_from_snapshot = LayoutManager.document_state_from_snapshot
        owner.document_fingerprint = lambda: manager.parametric_graph
        owner.capture_document_state = lambda: dict(graph=manager.parametric_graph, draft=None)
        owner.restore_document_state = lambda state, path: self.install(state and state['graph'])
        owner.write_document_snapshot = lambda path: save_snapshot(
            path, manager.current_part, [], [], feature_graph=manager.parametric_graph)
        owner.shortcut_registry = {}
        self.save_key = owner.register_shortcut('Save Project', 'Ctrl+S', self.docs.save)
        path = self.root / 'test.fcad'
        graph = block(4)
        save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
        self.payload = path.read_bytes()
        self.version = Version('file', 'urn:v1', 1, 'test.fcad', 'object-1')
        self.team = Mock()
        self.team.hubs.return_value = (Entry('h', 'Demo', 'hubs'),)
        self.team.projects.return_value = (Entry('p', 'Project', 'projects'),)
        self.team.project.return_value = Project('p', 'Project', 'root', '')
        self.team.contents.return_value = (Entry('file', 'test.fcad', 'items'),)
        self.team.tip.side_effect = lambda project, item: self.version
        self.team.download.side_effect = lambda version: self.payload
        self.team.publish.side_effect = self.publish
        self.enterContext(patch.object(fusion_vault, 'load', return_value='saved'))
        self.enterContext(patch.object(fusion_oauth, 'refresh',
                                       return_value=fusion_oauth.Tokens('mock-access', 'saved', 3600)))
        self.enterContext(patch('UI.main.fusion_team_dialog.FusionTeam', return_value=self.team))
        owner.data_panel_toggle.click()
        owner.data_panel.fusion_team_button.click()
        self.page = owner.data_panel.fusion_page
        self.wait()

    def install(self, graph):
        self.owner.action_manager.parametric_graph = graph
        self.owner.action_manager.current_part = graph.latest_solid if graph else None

    def publish(self, project, folder, name, data, previous, *, before_commit):
        if before_commit:
            before_commit()
        self.payload = data
        number = previous.number + 1 if previous else 1
        self.version = Version(previous.item if previous else 'new', f'urn:v{number}', number, name, f'obj{number}')
        return self.version

    def wait(self):
        deadline = monotonic() + 12
        while self.page.job and monotonic() < deadline:
            self.app.processEvents()
            sleep(.01)
        self.app.processEvents()
        self.assertIsNone(self.page.job, self.page.message.text())

    def open_file(self):
        files = self.page.files
        point = files.visualItemRect(files.item(0)).center()
        QtTest.QTest.mouseClick(files.viewport(), QtCore.Qt.LeftButton, pos=point)
        QtTest.QTest.mouseDClick(files.viewport(), QtCore.Qt.LeftButton, pos=point)
        self.wait()
        self.assertIsNotNone(self.docs.current.fusion, self.page.message.text())
        self.assertIsNone(self.app.activeModalWidget())
        return self.docs.current

    def test_double_click_and_ctrl_s_roundtrip_editable_graph_in_original_folder(self):
        doc = self.open_file()
        self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 192)
        self.assertIsNone(doc.path)
        self.assertFalse(doc.dirty)
        self.assertIn('Fusion Team', self.docs.tabs.tabText(0))
        self.install(block(9))
        self.docs.refresh()
        self.assertTrue(doc.dirty)
        self.page.open_action.trigger()
        self.team.download.assert_called_once()
        self.assertEqual(len(self.docs.documents), 1)
        self.page.stack.append(('other', 'Unrelated folder'))
        self.owner.data_panel_toggle.click()
        self.owner.window.activateWindow()
        self.app.processEvents()
        QtTest.QTest.keyClick(self.owner.window, QtCore.Qt.Key_S, QtCore.Qt.ControlModifier)
        self.wait()
        self.team.publish.assert_called_once()
        self.assertEqual(self.team.publish.call_args.args[:3], ('p', 'root', 'test.fcad'))
        self.assertEqual(doc.fusion.version.number, 2)
        self.assertFalse(doc.dirty)
        saved = load_snapshot(BytesIO(self.payload), include_feature_graph=True)[-1]
        self.assertAlmostEqual(saved.latest_solid.volume, 432)
        self.assertEqual(saved.features[0].parameters['dimensions'][0], 9)
        self.assertNotIn(b'mock-access', self.payload)
        self.assertFalse(self.docs.read_paths('recent'))

    def test_concurrent_remote_change_offline_and_other_login_never_publish(self):
        doc = self.open_file()
        self.install(block(7))
        self.version = replace(self.version, number=2, id='concurrent')
        self.docs.save()
        self.wait()
        self.assertTrue(doc.dirty)
        self.assertIn('version changed', self.page.message.text())
        self.owner.data_panel.project_offline = True
        self.assertFalse(self.docs.save())
        self.owner.data_panel.project_offline = False
        self.page.account_key = object()
        self.assertFalse(self.docs.save())
        self.team.publish.assert_not_called()
        self.assertEqual(doc.fusion.version.number, 1)

    def test_save_as_detaches_and_further_saves_stay_local(self):
        doc = self.open_file()
        path = self.root / 'local.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.assertTrue(self.docs.save(save_as=True))
        self.assertIsNone(doc.fusion)
        self.install(block(12))
        self.assertTrue(self.docs.save())
        self.assertAlmostEqual(load_snapshot(path)[0].volume, 576)
        self.team.publish.assert_not_called()

    def test_edits_during_publication_remain_dirty_and_pending_tab_cannot_close(self):
        doc = self.open_file()
        self.install(block(6))
        release = Event()
        self.addCleanup(release.set)

        def delayed(*args, **kwargs):
            release.wait(5)
            return self.publish(*args, **kwargs)

        self.team.publish.side_effect = delayed
        self.assertTrue(self.docs.save())
        self.assertFalse(self.docs.save())
        self.docs.close(0)
        self.assertIs(self.docs.current, doc)
        self.install(block(8))
        release.set()
        self.wait()
        self.assertTrue(doc.dirty)
        self.assertEqual(doc.fusion.version.number, 2)
        self.assertAlmostEqual(load_snapshot(BytesIO(self.payload))[0].volume, 288)
        self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 384)

    def test_failed_readback_does_not_move_baseline_or_retry(self):
        doc = self.open_file()
        self.install(block(9))
        self.team.download.side_effect = lambda version: b'wrong bytes'
        self.docs.save()
        self.wait()
        self.assertTrue(doc.dirty)
        self.assertFalse(doc.fusion_saving)
        self.assertEqual(doc.fusion.version.number, 1)
        self.assertIn('verified', self.page.message.text())
        self.team.publish.assert_called_once()

    def test_leaving_the_panel_cancels_a_pending_open(self):
        release = Event()
        self.team.download.side_effect = lambda _: (release.wait(5), self.payload)[1]
        original = self.docs.current
        self.page.enter(self.page.files.item(0))
        self.assertTrue(self.page.opening)
        self.owner.data_panel_toggle.click()
        release.set()
        self.wait()
        self.assertIs(self.docs.current, original)
        self.assertIsNone(original.fusion)
        self.team.publish.assert_not_called()

    def test_switching_tabs_does_not_retarget_an_inflight_cloud_save(self):
        doc = self.open_file()
        release = Event()

        def delayed(*args, **kwargs):
            release.wait(5)
            return self.publish(*args, **kwargs)

        self.install(block(9))
        self.team.publish.side_effect = delayed
        self.assertTrue(self.docs.save())
        self.assertTrue(self.docs.new())
        self.install(block(12))
        self.docs.refresh()
        release.set()
        self.wait()
        self.assertIsNone(self.docs.current.fusion)
        self.assertTrue(self.docs.current.dirty)
        self.assertFalse(doc.dirty)
        self.assertEqual(doc.fusion.version.number, 2)
        self.assertAlmostEqual(load_snapshot(BytesIO(self.payload))[0].volume, 432)

    def test_non_cad_files_and_revision_changes_fail_before_installing_any_document(self):
        self.assertFalse(fusion_documents.supported(Entry('i', 'other.pdf', 'items')))
        self.team.tip.side_effect = [self.version, replace(self.version, id='v2')]
        original = self.docs.current
        self.page.enter(self.page.files.item(0))
        self.wait()
        self.assertIs(self.docs.current, original)
        self.assertIsNone(original.fusion)
        self.assertIn('version changed', self.page.message.text())
        self.team.publish.assert_not_called()

    def test_import_does_not_overwrite_an_existing_fcad_or_race_a_new_one(self):
        self.team.contents.return_value = (Entry('archive', 'TEST.f3d', 'items'),
                                           Entry('taken', 'test.fcad', 'items'))
        self.version = replace(self.version, name='TEST.f3d', item='archive')
        self.page.refresh.click()
        self.wait()
        with patch.object(fusion_documents, '_read_graph', return_value=block(6)):
            doc = self.open_file()
        self.assertIsNone(doc.fusion.version)
        self.assertEqual(doc.fusion.name, 'TEST (2).fcad')
        self.install(block(8))
        self.team.contents.return_value += (Entry('race', 'test (2).fcad', 'items'),)
        self.assertTrue(self.docs.save())
        self.wait()
        self.assertIn('already exists', self.page.message.text())
        self.assertTrue(doc.dirty)
        self.team.publish.assert_not_called()

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_stored_body_is_explicitly_reported_as_geometry_only(self):
        source = _BUILD / 'Fusion-A-Hole.f3d'
        if not source.is_file():
            self.skipTest('No local Base Feature example')
        self.open_design(source.read_bytes(), 'f3d')
        self.assertIn('Only the geometry', self.page.message.text())
        self.assertFalse(hasattr(self.owner, 'fusion_history_button'))
        graph = self.owner.action_manager.parametric_graph
        self.assertEqual([step.kind for step in graph.features], ['frozen_body'])

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_native_spline_model_keeps_all_steps_after_edited_fillet_upload(self):
        path = _BUILD / '333333-Offline.f3d'
        if not path.is_file():
            self.skipTest('No local spline example')
        self.open_design(path.read_bytes(), 'f3d')
        graph = self.owner.action_manager.parametric_graph
        self.assertEqual(len(graph.features), 8)
        fillet = graph.features[-1]
        self.install(graph.replacing(replace(fillet, parameters=fillet.parameters | dict(radius=.13))))
        self.assertTrue(self.docs.save())
        self.wait()
        restored = load_snapshot(BytesIO(self.payload), include_feature_graph=True)[-1]
        self.assertEqual(len(restored.features), 8)
        self.assertEqual(restored.features[-1].parameters['radius'], .13)
        self.assertFalse(restored.blocked)

    def open_design(self, data, fmt):
        self.team.contents.return_value = (Entry('native', 'Gear', 'designs'),)
        self.team.archive_formats.return_value = 'revision', (fmt,)
        self.team.archive.return_value = (fmt, data)
        self.page.refresh.click()
        self.wait()
        doc = self.open_file()
        self.assertEqual(self.team.archive.call_args.args[:3], ('p', 'revision', fmt))
        self.team.publish.assert_not_called()
        self.assertTrue(self.page.archive.isVisible())
        self.assertIsNone(doc.fusion.version)
        self.assertEqual(doc.fusion.name, 'Gear.fcad')
        return doc

    def leaf(self):
        from UI.model.f3d_history_writer import export_history_f3d
        plane = Feature.create('Plane', 'datum_plane', dict(normal=[0, 0, 1]))
        circle = dict(type='circle', center=[5, 0], radius=3)
        sketch = Feature.create('Profile', 'planar_sketch', dict(entities=[circle]), plane.id)
        graph = FeatureGraph([plane, sketch, Feature.create('Pad', 'extrude', dict(distance=4), sketch.id)])
        return export_history_f3d(graph.latest_solid, self.root / 'gear.f3d', graph=graph).read_bytes()

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_verified_steps_remain_read_only_when_native_solid_check_fails(self):
        from UI.main.fusion_source_history import FusionSourceHistory
        data = self.leaf()
        with patch('UI.model.f3d_import._verify', side_effect=ValueError('unsupported solid')):
            doc = self.open_design(data, 'f3d')
        self.assertIn('read-only', self.page.message.text())
        graph = self.owner.action_manager.parametric_graph
        self.assertEqual([step.kind for step in graph.features], ['frozen_body'])
        self.assertEqual(doc.state['timeline'], dict(entries=[], cursor=0))
        button = self.owner.fusion_history_button
        self.assertTrue(button.isVisible())
        button.click()
        self.app.processEvents()
        dialog = self.app.activeModalWidget()
        self.assertIsInstance(dialog, FusionSourceHistory)
        try:
            table = dialog.table
            self.assertEqual([table.item(i, 1).text() for i in range(3)], ['Plane', 'Profile', 'Pad'])
            self.assertEqual(table.item(2, 2).text(), 'Extrude')
            self.assertFalse(table.item(2, 1).flags() & QtCore.Qt.ItemIsEditable)
            dialog.search.setText('extrude')
            self.assertTrue(table.isRowHidden(0))
            self.assertFalse(table.isRowHidden(2))
            self.assertEqual(table.item(2, 0).text(), '3')
        finally:
            dialog.reject()
        self.assertIs(self.owner.action_manager.parametric_graph, graph)
        self.assertFalse(doc.dirty)
        self.assertTrue(self.docs.new())
        self.assertTrue(button.isHidden())
        self.docs.tabs.setCurrentIndex(0)
        self.assertTrue(button.isVisible())

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_native_timeline_keeps_editable_ids_and_source_excludes_added_support_plane(self):
        from UI.main.timeline_widget import TimelineList
        source = _BUILD / 'Fusion-native.f3d'
        if not source.is_file():
            self.skipTest('No local native example')
        owner = self.owner
        widget = owner.timeline_widget = TimelineList()
        self.addCleanup(widget.deleteLater)
        owner.update_timeline_controls = Mock()
        doc = self.open_design(source.read_bytes(), 'f3d')
        graph = owner.action_manager.parametric_graph
        group, = doc.fusion_history
        self.assertEqual([step.kind for step in group.steps], ['planar_sketch', 'extrude'])
        self.assertEqual([step.name for step in group.steps], [f.name for f in graph.features[1:]])
        with patch('UI.main.heal_process.prewarm'):
            owner.refresh_timeline()
        self.assertEqual(widget.count(), 1 + len(graph.features))
        self.assertEqual([widget.item(i).data(QtCore.Qt.UserRole) for i in range(1, widget.count())],
                         [f.id for f in graph.features])
        self.assertEqual(widget.currentRow(), len(graph.features))
        self.docs.close(0)
        owner.refresh_timeline()
        self.assertTrue(owner.fusion_history_button.isHidden())

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_native_f3d_edit_and_two_saves_only_version_the_new_fcad(self):
        doc = self.open_design(self.leaf(), 'f3d')
        original = self.owner.action_manager.parametric_graph
        self.assertEqual([step.kind for step in original.features], ['datum_plane', 'planar_sketch', 'extrude'])
        for depth in (8, 12):
            feature = original.features[-1]
            self.install(original.replacing(replace(feature, parameters=feature.parameters | dict(distance=depth))))
            self.assertTrue(self.docs.save())
            self.wait()
            self.assertFalse(doc.dirty, self.page.message.text())
            self.assertEqual(doc.fusion.version.item, 'new')
            restored = load_snapshot(BytesIO(self.payload), include_feature_graph=True)[-1]
            self.assertEqual(restored.features[-1].parameters['distance'], depth)
            self.assertAlmostEqual(restored.latest_solid.volume, original.latest_solid.volume * depth / 4)
        first, last = self.team.publish.call_args_list
        self.assertEqual(first.args[:3], ('p', 'root', 'Gear.fcad'))
        self.assertIsNone(first.args[4])
        self.assertEqual(last.args[4].item, 'new')
        self.assertEqual(doc.fusion.version.number, 2)

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_f3z_open_edit_publish_and_reload_two_placed_occurrences(self):
        from test_f3z_import import POSE, archive, assembly
        other = POSE.copy()
        other[3] += 3
        doc = self.open_design(archive(assembly(self.leaf(), [POSE, other])), 'f3z')
        group, = doc.fusion_history
        self.assertEqual(group.component, 'part')
        self.assertEqual([s.name for s in group.steps], ['Plane', 'Profile', 'Pad'])
        graph = self.owner.action_manager.parametric_graph
        step, = graph.steps_of_kind('extrude')
        self.install(graph.replacing(replace(step, parameters=step.parameters | dict(distance=8))))
        self.assertTrue(self.docs.save())
        self.wait()
        self.assertFalse(doc.dirty, self.page.message.text())
        restored = load_snapshot(BytesIO(self.payload), include_feature_graph=True)[-1]
        self.assertEqual(len(restored.steps_of_kind('local_component_instance')), 1)
        self.assertCountEqual([tuple(round(x, 6) for x in s.center()) for s in restored.latest_solid.solids()],
                              [(20, 35, 44), (50, 35, 44)])

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_f3z_keeps_editable_parts_next_to_a_stored_body_and_warns(self):
        from test_f3z_import import POSE, archive, assembly
        source = _BUILD / 'Fusion-A-Hole.f3d'
        if not source.is_file():
            self.skipTest('No local Base Feature example')
        other = POSE.copy()
        other[3] += 6
        self.open_design(archive(assembly(self.leaf(), [POSE, other], second=source.read_bytes())), 'f3z')
        self.assertIn('without their original history', self.page.message.text())
        graph = self.owner.action_manager.parametric_graph
        self.assertEqual(len(graph.steps_of_kind('component_create')), 2)
        self.assertEqual(len(graph.steps_of_kind('frozen_body')), 1)
        feature, = graph.steps_of_kind('extrude')
        self.install(graph.replacing(replace(feature, parameters=feature.parameters | dict(distance=8))))
        self.assertTrue(self.docs.save())
        self.wait()
        restored = load_snapshot(BytesIO(self.payload), include_feature_graph=True)[-1]
        self.assertFalse(restored.blocked)
        self.assertEqual(len(restored.latest_solid.solids()), 2)
        self.assertAlmostEqual(restored.latest_solid.solids()[1].volume, graph.latest_solid.solids()[1].volume)

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_f3z_placed_pattern_with_variable_fillet_keeps_history_across_upload(self):
        from test_f3z_import import POSE, archive, assembly
        path = _BUILD / 'b81core/comboOK.f3d'
        if not path.is_file():
            self.skipTest('No combined feature sample')
        self.open_design(archive(assembly(path.read_bytes(), [POSE])), 'f3z')
        graph = self.owner.action_manager.parametric_graph
        step, = graph.steps_of_kind('fillet')
        args = step.parameters
        args['edge_groups'][0]['end_radius'] = 1.1
        self.install(graph.replacing(replace(step, parameters=args)))
        self.assertTrue(self.docs.save())
        self.wait()
        restored = load_snapshot(BytesIO(self.payload), include_feature_graph=True)[-1]
        self.assertFalse(restored.blocked)
        self.assertEqual(len(restored.latest_solid.solids()), 8)
        self.assertNotAlmostEqual(graph.latest_solid.volume, restored.latest_solid.volume, places=4)
        self.assertEqual(restored.features, self.owner.action_manager.parametric_graph.features)

    @skipUnless(_executable().is_file(), 'Requires local cadmpeg')
    def test_unresolved_f3z_requires_explicit_part_selection(self):
        from test_f3z_import import archive
        self.team.contents.return_value = (Entry('native', 'Unresolved', 'designs'),)
        self.team.archive_formats.return_value = 'version', ('f3z',)
        self.team.archive.return_value = ('f3z', archive({'part.f3d': self.leaf()}))
        self.page.refresh.click()
        self.wait()
        self.page.enter(self.page.files.item(0))
        self.wait()
        self.assertIsNone(self.docs.current.fusion)
        files = self.page.review.findChild(QtWidgets.QListWidget, 'fusionAssemblyMembers')
        self.assertEqual(files.count(), 1)
        files.setCurrentRow(0)
        files.itemActivated.emit(files.currentItem())
        self.wait()
        self.assertEqual(self.docs.current.fusion.member, 'part.f3d')
        self.assertEqual(self.docs.current.fusion.name, 'part.fcad')
        group, = self.docs.current.fusion_history
        self.assertEqual([s.kind for s in group.steps], ['datum_plane', 'planar_sketch', 'extrude'])
        self.team.publish.assert_not_called()
