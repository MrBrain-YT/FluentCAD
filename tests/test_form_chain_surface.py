"""Linked ordinary charts use saved Form topology, not the current face-list position."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from OCP.BRep import BRep_Builder
from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_ARCHIVE, check_saved_form_bridge_chain
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.form_chain_surface import FORM_CHAIN_SURFACE_ARCHIVE, FORM_CHAIN_SURFACE_KIND, chain_chart_identity
from UI.model.form_plane_output import _copy_matches
from UI.model.shell_face_region import OpenShellTopology
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from UI.model.surface_body_mirror import SURFACE_MIRROR_KIND
from UI.model.native_surface_selection import SurfaceDisplaySource
from test_elliptic_spline_projection_links import rewrite_manifest
from test_form_bridge_chain_history import authored_chain
import test_form_bridge_finish_surface as hosted
from test_planar_patch_surface import _brep


def model(axis='v', length=5):
    graph, planes, bridges, support, chain = authored_chain(axis=axis, length=length)
    return graph.inserting(len(graph.features), [chain]), planes, bridges, support, chain


def copied(chain, member):
    return Feature.create(f'Копия: {member.name}', FORM_CHAIN_SURFACE_KIND, {'source_face_id': member.id}, chain.id)


class CopyFormChainChartTest(TestCase):
    def assert_exact(self, graph, member, output, chain):
        body = graph.results[output.id]
        self.assertIs(type(body), SurfaceBody)
        self.assertEqual(body.operation, FORM_CHAIN_SURFACE_KIND)
        shell = graph.results[chain.id]
        source = shell.source_faces[shell.source_ids.index(member.id)]
        self.assertTrue(_copy_matches(source, body.face))
        self.assertFalse(body.face.wrapped.IsPartner(source.wrapped))
        sides, original = _chart_boundary_edges(body.face), _chart_boundary_edges(source)
        self.assertEqual(set(sides), set(original))
        for key in original:
            self.assertFalse(sides[key].wrapped.IsPartner(original[key].wrapped))
            self.assertAlmostEqual(sides[key].length, original[key].length, places=8)
        return body.face

    def test_multiple_outputs_copy_selected_original_charts_in_one_graph_without_resewing(self):
        for axis in ('u', 'v'):
            with self.subTest(axis=axis):
                graph, planes, bridges, _, chain = model(axis)
                shell = graph.results[chain.id]
                raw = _brep(shell.shell)
                steps = (copied(chain, bridges[2]), copied(chain, planes[1]), copied(chain, planes[-1]))
                with patch('UI.model.form_bridge_chain._build_shell', side_effect=AssertionError('Do not resew')):
                    with patch('UI.model.form_bridge_chain.check_saved_form_bridge_chain',
                               wraps=check_saved_form_bridge_chain) as check:
                        draft = graph.inserting(len(graph.features), steps)
                    self.assertEqual(check.call_count, 1)
                self.assertIs(draft.results[chain.id], shell)
                self.assertEqual(_brep(shell.shell), raw)
                for member, output in zip((bridges[2], planes[1], planes[-1]), steps, strict=True):
                    self.assertEqual(feature_dependencies(output), {chain.id, member.id})
                    self.assert_exact(draft, member, output, chain)
                self.assertEqual({step.id for step in draft.deletion_order(chain.id)}, {chain.id, *(item.id for item in steps)})
                self.assertIsNone(draft.latest_solid_id)

    def test_ordinary_chart_feeds_mirror_until_its_original_is_removed_from_the_chain(self):
        graph, planes, bridges, support, chain = model()
        member = bridges[-1]
        output = copied(chain, member)
        mirror_plane = Feature.create('Плоскость отражения', 'datum_plane', {'origin': [0., 0., 40.]})
        mirror = Feature.create('Отражённая грань', SURFACE_MIRROR_KIND,
                                {'support': {'kind': 'plane', 'feature_id': mirror_plane.id}, 'offset': 0.}, output.id)
        draft = graph.inserting(len(graph.features), [output, mirror_plane, mirror])
        initial = self.assert_exact(draft, member, output, chain)
        self.assertAlmostEqual(draft.results[mirror.id].face.center().Z + initial.center().Z, 80., places=8)
        draft.edit(support.id, parameters={**support.parameters, 'origin': [8., -4., 7.]})
        moved = self.assert_exact(draft, member, output, chain)
        self.assertAlmostEqual(moved.center().X - initial.center().X, 5., places=7)
        self.assertAlmostEqual(draft.results[mirror.id].face.center().X, moved.center().X, places=7)
        draft.edit(chain.id, parameters={'bridges': [item.id for item in bridges[:2]]})
        self.assertIn(member.id, draft.results)
        self.assertIn(chain.id, draft.results)
        self.assertIn('no longer in this Form chain', draft.blocked[output.id])
        self.assertIn(mirror.id, draft.blocked)
        self.assertNotIn(output.id, draft.results)
        self.assertNotIn(mirror.id, draft.results)
        with TemporaryDirectory() as folder:
            target = Path(folder, 'Укороченная цепочка формы.fcad')
            save_snapshot(target, None, [], [], feature_graph=draft)
            reopened = load_snapshot(target, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), draft.to_data())
        self.assertIn(member.id, reopened.results)
        self.assertIn(chain.id, reopened.results)
        self.assertNotIn(member.id, reopened.results[chain.id].source_ids)
        self.assertIn('no longer in this Form chain', reopened.blocked[output.id])
        self.assertIn(mirror.id, reopened.blocked)
        self.assertNotIn(output.id, reopened.results)
        self.assertNotIn(mirror.id, reopened.results)
        draft = reopened
        draft.edit(chain.id, parameters=chain.parameters)
        self.assert_exact(draft, member, output, chain)
        self.assertIn(mirror.id, draft.results)
        draft.edit(planes[-1].id, suppressed=True)
        self.assertIn(chain.id, draft.blocked)
        self.assertIn(output.id, draft.blocked)
        self.assertNotIn(output.id, draft.results)

    def test_no_fallback_to_another_chart_for_bad_native_record_or_failed_tolerance(self):
        graph, planes, bridges, _, chain = model()
        saved = graph.results[chain.id]
        output = copied(chain, bridges[2])
        for damaged in (replace(saved, source_faces=saved.source_faces[::-1]),
                        replace(saved, source_ids=saved.source_ids[::-1])):
            graph.results[chain.id] = damaged
            draft = graph.inserting(len(graph.features), [output])
            self.assertNotIn(output.id, draft.results)
            self.assertIn('saved Form chain', draft.blocked[output.id])
        graph.results[chain.id] = saved
        rim = _chart_boundary_edges(saved.source_faces[-1])['v+']
        BRep_Builder().UpdateEdge(rim.wrapped, 1.e-4)
        draft = graph.inserting(len(graph.features), [output])
        self.assertNotIn(output.id, draft.results)
        self.assertIn('excessive tolerance', draft.blocked[output.id])
        self.assertTrue(graph.results[planes[-1].id].face.is_valid)

    def test_rejects_foreign_or_duplicate_identity_and_invalid_schema(self):
        graph, planes, bridges, _, chain = model()
        first = copied(chain, planes[0])
        draft = graph.inserting(len(graph.features), [first])
        second = copied(chain, planes[0])
        with self.assertRaisesRegex(RebuildError, 'already has a linked ordinary surface'):
            draft.inserting(len(draft.features), [second])
        draft.edit(first.id, suppressed=True)
        self.assert_exact(draft.inserting(len(draft.features), [second]), planes[0], second, chain)
        wrong = replace(first, input_id=bridges[0].id)
        with self.assertRaisesRegex(RebuildError, 'earlier finished Form chain'):
            graph.inserting(len(graph.features), [wrong])
        for value in ({}, {'source_face_id': 2}, {'source_face_id': ''},
                      {'source_face_id': planes[0].id, 'face_index': 0}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'original chart identity'):
                chain_chart_identity(value)

    def test_copy_archive_requires_new_revision_and_replays_original_id(self):
        graph, _planes, bridges, _, chain = model('u', 4)
        source = bridges[1]
        output = copied(chain, source)
        draft = graph.inserting(len(graph.features), [output])
        draft.edit(source.id, name='Переименованный исходный мост')
        with TemporaryDirectory() as folder:
            target, downgraded = (Path(folder) / name for name in ('Форма.fcad', 'old.fcad'))
            save_snapshot(target, None, [], [], feature_graph=draft)
            with ZipFile(target) as file:
                self.assertEqual(json.loads(file.read('manifest.json'))['version'], FORM_CHAIN_SURFACE_ARCHIVE)
            rewrite_manifest(target, downgraded, lambda manifest: manifest.update(version=FORM_BRIDGE_CHAIN_ARCHIVE))
            with self.assertRaisesRegex(ValueError, 'Unsupported.*archive data'):
                load_snapshot(downgraded, include_feature_graph=True)
            reopened = load_snapshot(target, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), draft.to_data())
        self.assert_exact(reopened, source, output, chain)

    def test_native_flood_selection_retains_original_member_order_or_rejects_ambiguous_mesh(self):
        graph, planes, bridges, _, chain = model()
        native = graph.results[chain.id]
        display = SurfaceDisplaySource(chain.id, native, None, b123d_to_pro_mesh(native.shell))
        topology = OpenShellTopology(display)
        self.assertTrue(topology.can_copy_form_charts)
        self.assertFalse(topology.can_unstitch)
        self.assertEqual(len(topology.seams), 8)
        for member in (planes[-1], bridges[1], planes[0]):
            index = topology.face_sources.index(member.id)
            single = topology.region(index, topology.seam_edges(index))
            self.assertEqual(single.source_face_ids, (member.id,))
            self.assertEqual(topology.restore(topology.bookmark(single)).source_face_ids, (member.id,))
            self.assertEqual(set(topology.mesh_for(single.faces).cell_data['face_id']), {index})
        bad = replace(native, source_ids=(native.source_ids[0],) * len(native.source_ids))
        witness = SurfaceDisplaySource(chain.id, bad, None, display.mesh)
        with self.assertRaisesRegex(ValueError, 'unambiguously|repeated source'):
            OpenShellTopology(witness)


class CopyFormChainChartDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp

    def install(self, graph):
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        self.manager.project_selection.surface_scene = self.scene

    def act(self, chain, driver):
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'copyFormChainChartsTool')
                self.assertEqual(dialog.windowTitle(), 'Копировать исходные грани цепочки формы')
                driver(dialog, self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, drive)
        result = self.owner.open_copy_form_chain_charts(chain.id)
        if errors:
            raise errors[0]
        self.assertFalse(self.highlight())
        return result

    def highlight(self):
        return [actor for name, actor in self.plotter.actors.items() if name.startswith('form-chain-chart-preview-')]

    def test_native_region_seeds_original_checkboxes_browser_exposes_command_and_apply_is_atomic(self):
        graph, planes, bridges, _, chain = model('v', 4)
        self.install(graph)
        before = graph.to_data()
        browser = ModelBrowser(self.owner.window)
        browser.manager = self.manager
        browser._translate = self.owner.shell_language.text
        target = QtWidgets.QTreeWidgetItem(browser, [chain.name])
        target.setData(0, QtCore.Qt.UserRole, ('surface_body', chain.id))
        menu = browser._object_menu(target)
        command = next(action for action in menu.actions() if action.text() == 'Копировать исходные грани цепочки формы…')
        emitted = []
        browser.command_requested.connect(emitted.append)
        command.trigger()
        self.assertEqual(emitted, [f'surface_body_copy_form_charts:{chain.id}'])
        self.assertTrue(any(action.text() == browser._translate('Select Shell Region…') for action in menu.actions()))

        topo = OpenShellTopology(self.scene.selection_source(graph, chain.id))
        index = topo.face_sources.index(bridges[1].id)
        region = topo.region(index, topo.seam_edges(index))
        self.assertTrue(self.manager.project_selection.select_shell_region(region, topo))

        def preview(dialog, buttons, apply):
            self.assertEqual(tuple(key for key, check in zip(dialog.identities, dialog.faces, strict=True)
                                   if check.isChecked()), (bridges[1].id,))
            self.assertEqual(len(self.highlight()), 1)
            dialog.faces[dialog.identities.index(planes[-1].id)].click()
            self.assertEqual(len(self.highlight()), 2)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in self.highlight()))
            self.assertTrue(self.scene.actors[chain.id].GetVisibility())
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            buttons.button(QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.act(chain, lambda dialog, buttons: preview(dialog, buttons, False)))
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.act(chain, lambda dialog, buttons: preview(dialog, buttons, True)))
        after = self.manager.parametric_graph
        steps = after.features[-2:]
        self.assertEqual([step.parameters['source_face_id'] for step in steps], [bridges[1].id, planes[-1].id])
        self.assertEqual({step.kind for step in steps}, {FORM_CHAIN_SURFACE_KIND})
        self.assertTrue(all(step.id in self.scene.actors for step in steps))
        self.assertTrue(self.scene.actors[chain.id].GetVisibility())
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_stale_selection_cannot_publish_or_preview_and_existing_chart_is_not_duplicated(self):
        graph, planes, bridges, _, chain = model('u', 3)
        prior = copied(chain, planes[0])
        graph = graph.inserting(len(graph.features), [prior])
        self.install(graph)
        altered = graph.replacing(replace(bridges[0], name='Обновлённый мост'))

        def stale(dialog, buttons):
            self.assertNotIn(planes[0].id, dialog.identities)
            self.assertIn(planes[-1].id, dialog.identities)
            apply = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            apply.click()
            self.assertIn('хотя бы одну', dialog.message.text())
            self.install(altered)
            dialog.faces[-1].click()
            self.assertFalse(self.highlight())
            self.assertIn('Модель изменилась', dialog.message.text())
            apply.click()
            self.assertIn('Модель изменилась', dialog.message.text())
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.act(chain, stale))
        self.assertIs(self.manager.parametric_graph, altered)
        self.assertFalse(self.manager.graph_undo)
