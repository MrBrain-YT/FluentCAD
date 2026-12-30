"""Real OCCT handoff, Qt scope, and safe publication without Autodesk installed."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
from PySide6 import QtWidgets

from test_component_copy_export import design
from UI.main.fusion_archive_dialog import FusionArchiveDialog, export_fusion_archive
from UI.model.component_graph import prepare_child_component
from UI.model.component_placement import (
    PLACEMENT_KIND, RIGID_POSITION_SET_KIND, prepare_placement, prepare_position_set, rigid_arguments,
)
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_archive import archive_groups, archive_plan, prepare_fusion_archive, prepare_fusion_script
from UI.model.linked_occurrence import prepare_linked_instance


def moved(graph, key):
    source, args = prepare_placement(graph, key, (4., -3., 6.))
    move = Feature.create('Position', PLACEMENT_KIND, args, source)
    return graph.inserting(len(graph.features), [move])


def rotated_copy():
    graph, identity, key = design()
    graph, copy = prepare_linked_instance(moved(graph, key), identity, (8., 30., -2.))
    graph.edit(copy, parameters={**graph.feature_step(copy).parameters, 'rotation': ['Z', 90.]})
    return graph


def nested_design():
    graph, identity, key = design()
    graph, intermediate = prepare_child_component(graph, identity, 'Узел/1:2')
    child = graph.results[intermediate].occurrence.identity
    graph, leaf = prepare_child_component(graph, child, 'Two blocks')
    source = graph.latest_solid_id
    transfer = Feature.create('Own middle block', 'component_assign', {
        'destination': leaf, 'body_ids': [graph.body_names[source][1]]}, source)
    graph = graph.inserting(len(graph.features), [transfer])
    return moved(graph, key)


class FusionArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.part = cad.Compound([cad.Box(2, 4, 8), cad.Pos(28, -10, 4) * cad.Cylinder(4, 17)])

    def owner(self):
        manager = SimpleNamespace(current_part=self.part, sketch_editing=False, interaction_locked=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        return SimpleNamespace(window=window, action_manager=manager, documents=SimpleNamespace(current=object()))

    def history_owner(self, *, sketch_only=False):
        support = Feature.create('Plane', 'datum_plane', {'normal': [0, 0, 1]})
        sketch = Feature.create('Outline', 'rectangle_sketch', {'width': 50, 'height': 20}, support.id)
        steps = [support, sketch]
        if not sketch_only:
            steps.append(Feature.create('Pad', 'extrude', {'distance': 6}, sketch.id))
        owner = self.owner()
        graph = FeatureGraph(steps)
        owner.action_manager.parametric_graph = graph
        owner.action_manager.current_part = graph.latest_solid
        return owner

    def test_self_contained_script_and_real_world_space_step_in_mm(self):
        destination = self.root / 'Геометрия сборки'
        destination.mkdir()
        with patch('sys._MEIPASS', str(Path(__file__).resolve().parents[1]), create=True):
            folder = prepare_fusion_script(self.part, destination, 'f3d')
        self.assertEqual({p.name for p in folder.iterdir()}, {
            folder.name + '.py', folder.name + '.manifest', 'job.json', 'part_0001.step'})
        manifest = json.loads((folder / f'{folder.name}.manifest').read_text('utf-8'))
        self.assertEqual((manifest['autodeskProduct'], manifest['type']), ('Fusion', 'script'))
        job = json.loads((folder / 'job.json').read_text('utf-8'))
        self.assertFalse(job['cloud_consent'])
        self.assertEqual(len(job['parts']), 1)
        step = folder / 'part_0001.step'
        self.assertIn('SI_UNIT(.MILLI.,.METRE.)', step.read_text('ascii'))
        bodies = cad.import_step(step).solids()
        self.assertEqual(len(bodies), 2)
        for body, source in zip(bodies, self.part.solids()):
            self.assertTrue(body.is_valid)
            self.assertAlmostEqual((body.center() - source.center()).length, 0)
            self.assertAlmostEqual(body.volume, source.volume)
        self.assertIn(cad.GeomType.CYLINDER, [face.geom_type for face in bodies[1].faces()])
        second = prepare_fusion_script(self.part, destination, 'f3d')
        self.assertNotEqual(second, folder)
        self.assertTrue(step.is_file())

    def test_groups_by_occurrence_including_a_translated_copy_and_unowned_solid(self):
        graph, identity, _ = design()
        graph, _ = prepare_linked_instance(graph, identity, (0., 40., 0.))
        groups = archive_groups(graph.latest_solid, graph)
        self.assertEqual(groups, ((0, 2), (1,), (3, 4)))
        folder = prepare_fusion_archive(graph.latest_solid, self.root, 'f3z', graph=graph, cloud_consent=True)
        solids = graph.latest_solid.solids()
        steps = sorted(folder.glob('*.step'))
        self.assertEqual(len(steps), 2)
        nodes = json.loads((folder / 'job.json').read_text('utf-8'))['occurrences']
        self.assertEqual([entry['part'] for entry in nodes], [0, 0, 1])
        self.assertEqual(nodes[1]['pose_mm'][3::4], [0., 40., 0.])
        for indices, step in zip(groups[:2], steps, strict=True):
            imported = cad.import_step(step).solids()
            self.assertEqual(len(imported), len(indices))
            for body, index in zip(imported, indices):
                self.assertAlmostEqual((body.center() - solids[index].center()).length, 0)
                self.assertAlmostEqual(body.volume, solids[index].volume)
        self.assertFalse(list(folder.glob('*.f3*')))

    def test_real_local_step_and_placed_rotated_occurrences_reconstruct_world_solids(self):
        graph = rotated_copy()
        part = graph.latest_solid
        before = [body.center() for body in part.solids()]
        for kind in ('f3d', 'f3z'):
            folder = prepare_fusion_script(part, self.root, kind, graph=graph, cloud_consent=kind == 'f3z')
            job = json.loads((folder / 'job.json').read_text('utf-8'))
            self.assertEqual(len(job['parts']), 2)
            first, copy, free = job['occurrences']
            self.assertEqual([first['part'], copy['part'], free['part']], [0, 0, 1])
            self.assertEqual(first['name'], 'Two blocks')
            self.assertEqual(copy['name'], first['name'])
            self.assertEqual(first['pose_mm'][3::4], [4., -3., 6.])
            for value, expected in zip(copy['pose_mm'], (0, -1, 0, 11, 1, 0, 0, 34, 0, 0, 1, 4), strict=True):
                self.assertAlmostEqual(value, expected)
            local = cad.import_step(folder / 'part_0001.step').solids()
            self.assertEqual([round(s.center().X) for s in local], [0, 28])
            self.assertAlmostEqual(local[0].center().length, 0.)
            restored = []
            for node in job['occurrences']:
                path = folder / f"part_{node['part'] + 1:04d}.step"
                for body in cad.import_step(path).solids():
                    point = (*body.center(), 1.)
                    restored.append(tuple(round(sum(a * b for a, b in zip(node['pose_mm'][i:i + 4], point)), 6)
                                          for i in (0, 4, 8)))
            # OCCT's original centroids can also carry rotation roundoff.
            expected = [tuple(round(value, 6) for value in center) for center in before]
            self.assertEqual(sorted(restored), sorted(expected))
        self.assertEqual([body.center() for body in part.solids()], before)

    def test_nested_empty_parent_and_duplicate_labels_preserve_independent_parts(self):
        graph = nested_design()
        plan = archive_plan(graph.latest_solid, graph)
        self.assertEqual([p.indices for p in plan.parts], [(0, 2), (1,)])
        self.assertEqual([n.name for n in plan.occurrences], ['Two blocks', 'Узел_1_2', 'Two blocks (2)'])
        self.assertEqual([(n.parent, n.part) for n in plan.occurrences], [(None, 0), (0, None), (1, 1)])
        # A non-grounded child stays in world space while the parent moves.
        self.assertEqual([n.pose_mm[3::4] for n in plan.occurrences],
                         [(4., -3., 6.), (-4., 3., -6.), (0., 0., 0.)])

    def test_inverse_frame_removes_rotation_about_offset_pivot_from_real_step(self):
        graph, identity, _ = design()
        plan = prepare_position_set(graph, [identity], allow_single=True)
        motion = RootRigidMotion(translation=(7., 8., 9.), rotation=(15., -31., 60.), pivot=(3., 5., -4.))
        turn = Feature.create('Rotate', RIGID_POSITION_SET_KIND, rigid_arguments(plan, [motion]), plan.source)
        graph = graph.inserting(len(graph.features), [turn])
        graph, _ = prepare_linked_instance(graph, identity, (0., 40., 0.))
        folder = prepare_fusion_script(graph.latest_solid, self.root, 'f3d', graph=graph)
        nodes = json.loads((folder / 'job.json').read_text('utf-8'))['occurrences']
        self.assertEqual([node['part'] for node in nodes], [0, 0, 1])
        for body, x in zip(cad.import_step(folder / 'part_0001.step').solids(), (0., 28.), strict=True):
            self.assertAlmostEqual((body.center() - cad.Vector(x, 0., 0.)).length, 0.)
            self.assertAlmostEqual((body.bounding_box().size - cad.Vector(3., 4., 5.)).length, 0., places=5)

    def test_unproven_instance_is_exported_separately_even_for_equal_volumes(self):
        graph, identity, _ = design()
        graph, _ = prepare_linked_instance(graph, identity, (0., 40., 0.))
        bodies = list(graph.latest_solid.solids())
        bodies[-1] = bodies[-1].moved(cad.Pos(0., 1., 0.))
        shape = cad.Part(bodies)
        source = SimpleNamespace(latest_solid=shape, latest_solid_id=graph.latest_solid_id,
                                 body_names=graph.body_names, features=graph.features, results=graph.results)
        plan = archive_plan(shape, source)
        self.assertEqual([n.part for n in plan.occurrences], [0, 1, 2])
        self.assertEqual(plan.parts[1].indices, (3, 4))

    def test_ambiguous_names_do_not_merge_solids(self):
        graph, _, _ = design()
        names = graph.body_names[graph.latest_solid_id]
        ambiguous = SimpleNamespace(
            latest_solid=graph.latest_solid, latest_solid_id=graph.latest_solid_id,
            body_names={graph.latest_solid_id: (names[0], names[0], names[2])},
            features=graph.features, results=graph.results)
        self.assertEqual(archive_groups(graph.latest_solid, ambiguous), ((0,), (1,), (2,)))

    def test_invalid_requests_and_staging_failures_publish_nothing(self):
        for part, kind, consent in ((None, 'f3d', False), (self.part, 'zip', True),
                                    (self.part, 'f3z', False), (self.part, 'f3z', 1)):
            with self.assertRaises(ValueError):
                prepare_fusion_archive(part, self.root, kind, cloud_consent=consent)

        def changed():
            raise ValueError('changed model')

        with self.assertRaisesRegex(ValueError, 'changed model'):
            prepare_fusion_script(self.part, self.root, 'f3d', verify_source=changed)
        with patch('UI.model.fusion_archive.save_step_solids', side_effect=OSError('STEP failed')):
            with self.assertRaisesRegex(OSError, 'STEP failed'):
                prepare_fusion_archive(self.part, self.root, 'f3z', cloud_consent=True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_job_folder_is_never_replaced(self):
        with patch('UI.model.fusion_archive.uuid4', return_value=uuid4()):
            original = prepare_fusion_script(self.part, self.root, 'f3d')
            before = {p.name: p.read_bytes() for p in original.iterdir()}
            with self.assertRaises(FileExistsError):
                prepare_fusion_script(cad.Box(1, 2, 3), self.root, 'f3d')
        self.assertEqual([original], list(self.root.iterdir()))
        self.assertEqual(before, {p.name: p.read_bytes() for p in original.iterdir()})

    def test_rename_after_review_cancels_even_with_same_solid_and_grouping(self):
        graph = rotated_copy()
        owner = self.owner()
        owner.action_manager.parametric_graph = graph
        owner.action_manager.current_part = graph.latest_solid

        def consent(host, dialog):
            dialog.format.setCurrentIndex(1)
            self.assertIn('2 linked designs', dialog.distributed.text())
            self.assertIn('3 external occurrences', dialog.distributed.text())
            dialog.consent.click()
            dialog.prepare.click()
            return dialog.result()

        def rename(*args):
            key = next(step.id for step in graph.features if step.kind == 'component_create')
            current = graph.results[key]
            graph.results[key] = replace(current, definition=replace(current.definition, name='Changed'))
            return str(self.root)

        with patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=consent), \
                patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', side_effect=rename) as choose:
            self.assertFalse(export_fusion_archive(owner))
            choose.assert_called_once()
            self.assertIn('model changed', notice.call_args.args[2])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_consent_off_by_default_and_reset_on_switch(self):
        dialog = FusionArchiveDialog(3, 2, russian=True)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.format.currentData(), 'f3d')
        self.assertTrue(dialog.base.isChecked())
        self.assertFalse(dialog.history.isEnabled())
        self.assertEqual(dialog.prepare.text(), 'Экспорт')
        self.assertTrue(dialog.prepare.isEnabled())
        self.assertTrue(dialog.consent.isHidden())
        self.assertEqual([label for label in dialog.findChildren(QtWidgets.QLabel) if not label.isHidden()],
                         [dialog.single])
        self.assertIn('одном локальном файле .f3d', dialog.single.text())
        dialog.format.setCurrentIndex(1)
        self.assertEqual(dialog.prepare.text(), 'Подготовить')
        self.assertTrue(dialog.history.isHidden())
        self.assertTrue(dialog.base.isHidden())
        self.assertTrue(dialog.single.isHidden())
        self.assertFalse(dialog.script.isHidden())
        self.assertFalse(dialog.prepare.isEnabled())
        self.assertFalse(dialog.consent.isHidden())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        dialog.consent.click()
        self.assertTrue(dialog.prepare.isEnabled())
        dialog.format.setCurrentIndex(0)
        self.assertEqual(dialog.prepare.text(), 'Экспорт')
        self.assertTrue(dialog.script.isHidden())
        dialog.format.setCurrentIndex(1)
        self.assertFalse(dialog.consent.isChecked())
        self.assertFalse(dialog.prepare.isEnabled())

    def test_editable_f3d_exports_directly_by_default(self):
        owner = self.history_owner()
        owner.shell_language = SimpleNamespace(locale='Russian', text=str)
        graph = owner.action_manager.parametric_graph
        target = self.root / 'Розетка.f3d'

        def choose(host, dialog):
            self.assertIsInstance(dialog, FusionArchiveDialog)
            self.assertEqual(dialog.history.text(), 'Редактируемая история')
            self.assertTrue(dialog.history.isChecked())
            self.assertEqual(dialog.base.text(), 'Базовое тело')
            self.assertTrue(dialog.base.isEnabled())
            self.assertTrue(dialog.single.isHidden())
            self.assertFalse(dialog.history_info.isHidden())
            self.assertTrue(dialog.script.isHidden())
            self.assertTrue(dialog.consent.isHidden())
            self.assertEqual(dialog.prepare.text(), 'Экспорт')
            dialog.prepare.click()
            return dialog.result()

        from UI.model.f3d_history_writer import export_history_f3d
        from UI.model.f3d_timeline import verify_timeline

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=choose) as review, \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target.with_suffix('')), '')), \
                patch('UI.model.f3d_history_writer.export_history_f3d', wraps=export_history_f3d) as export:
            self.assertTrue(export_fusion_archive(owner))
        self.assertEqual(verify_timeline(target, ['datum_plane', 'planar_sketch', 'extrude']),
                         ['Plane', 'Outline', 'Pad'])
        review.assert_called_once()
        export.assert_called_once()
        self.assertIs(export.call_args.args[0], graph.latest_solid)
        self.assertEqual(export.call_args.args[1], target)
        self.assertIs(export.call_args.kwargs['graph'], graph)
        self.assertTrue(export.call_args.kwargs['russian'])
        self.assertEqual(list(self.root.iterdir()), [target])
        self.assertIn(target.name, owner.window.statusBar().currentMessage())

    def test_empty_graph_leaves_only_base_body_enabled_for_f3d(self):
        owner = self.owner()
        owner.action_manager.parametric_graph = FeatureGraph()

        def cancel(host, dialog):
            self.assertFalse(dialog.history.isEnabled())
            self.assertTrue(dialog.base.isChecked())
            self.assertTrue(dialog.base.isEnabled())
            return QtWidgets.QDialog.Rejected

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=cancel) as review:
            self.assertFalse(export_fusion_archive(owner))
        review.assert_called_once()

    def test_sketch_without_a_body_exports_only_local_f3d_history(self):
        owner = self.history_owner(sketch_only=True)
        target = self.root / 'Sketch.f3d'

        def choose(host, dialog):
            self.assertEqual(dialog.format.count(), 1)
            self.assertEqual(dialog.format.currentData(), 'f3d')
            self.assertTrue(dialog.history.isChecked())
            self.assertFalse(dialog.base.isEnabled())
            self.assertEqual(dialog.prepare.text(), 'Export')
            dialog.prepare.click()
            return dialog.result()

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=choose) as review, \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')), \
                patch('UI.model.f3d_history_writer.export_history_f3d', return_value=target) as export:
            self.assertTrue(export_fusion_archive(owner))
        review.assert_called_once()
        export.assert_called_once()
        self.assertEqual(export.call_args.args, (None, target))
        self.assertIs(export.call_args.kwargs['graph'], owner.action_manager.parametric_graph)
        self.assertFalse(export.call_args.kwargs['russian'])
        self.assertIn(target.name, owner.window.statusBar().currentMessage())

    def test_editing_a_sketch_before_history_publication_cancels_export(self):
        owner = self.history_owner(sketch_only=True)
        target = self.root / 'Sketch.f3d'

        def edit_sketch(part, path, *, graph, verify_source, **kwargs):
            graph.edit(graph.features[-1].id, parameters={'width': 70, 'height': 20})
            verify_source()
            self.fail('Changed sketch accepted')

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')), \
                patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                patch('UI.model.f3d_history_writer.export_history_f3d', side_effect=edit_sketch) as export:
            self.assertFalse(export_fusion_archive(owner))
        export.assert_called_once()
        self.assertIn('model changed', notice.call_args.args[2])
        self.assertFalse(owner.window.statusBar().currentMessage())
        self.assertFalse(target.exists())

    def test_f3d_explicit_base_body_exports_to_one_local_file_without_script_or_instructions(self):
        owner = self.owner()
        owner.shell_language = SimpleNamespace(locale='Russian', text=str)
        graph = rotated_copy()
        owner.action_manager.parametric_graph = graph
        owner.action_manager.current_part = graph.latest_solid
        target = self.root / 'Сборка.F3D'

        def choose(host, dialog):
            self.assertIs(host, owner)
            self.assertIsInstance(dialog, FusionArchiveDialog)
            self.assertTrue(dialog.history.isChecked())
            dialog.base.click()
            self.assertFalse(dialog.history.isChecked())
            self.assertFalse(dialog.single.isHidden())
            self.assertTrue(dialog.history_info.isHidden())
            self.assertEqual(dialog.prepare.text(), 'Экспорт')
            dialog.prepare.click()
            return dialog.result()

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=choose) as review, \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')) as save, \
                patch.object(QtWidgets.QFileDialog, 'getExistingDirectory') as folder, \
                patch('UI.main.fusion_archive_dialog.prepare_fusion_archive') as prepare, \
                patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                patch('UI.model.fusion_f3d.export_f3d', return_value=target) as export:
            self.assertTrue(export_fusion_archive(owner))
            review.assert_called_once()
            save.assert_called_once()
            self.assertIn('*.f3d', save.call_args.args[3])
            self.assertEqual(save.call_args.kwargs['options'], QtWidgets.QFileDialog.DontConfirmOverwrite)
            folder.assert_not_called()
            prepare.assert_not_called()
            notice.assert_not_called()
            export.assert_called_once()
            self.assertIs(export.call_args.args[0], graph.latest_solid)
            self.assertEqual(str(export.call_args.args[1]), str(target))
            self.assertIs(export.call_args.kwargs['graph'], graph)
            self.assertIs(export.call_args.kwargs['russian'], True)
            self.assertIn(target.name, owner.window.statusBar().currentMessage())

    def test_f3d_reviews_final_filename_and_rechecks_it_before_replacing(self):
        with self.subTest(mode='base'):
            self.check_overwrite(self.owner(), 'UI.model.fusion_f3d.export_f3d')
        with self.subTest(mode='history'):
            self.check_overwrite(self.history_owner(), 'UI.model.f3d_history_writer.export_history_f3d')

    def check_overwrite(self, owner, writer):
        target = self.root / 'design.f3d'
        target.write_bytes(b'old design')

        def concurrent_save(part, path, *, verify_source, **kwargs):
            path.write_bytes(b'another application saved here')
            verify_source()

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(self.root / 'design'), '')), \
                patch('UI.main.export_overwrite_review.run_viewport_tool', return_value=QtWidgets.QDialog.Rejected) as review, \
                patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                patch(writer, side_effect=concurrent_save) as export:
            self.assertFalse(export_fusion_archive(owner))
            review.assert_called_once()
            listing = review.call_args.args[1].findChild(QtWidgets.QListWidget)
            self.assertEqual(listing.item(0).text(), str(target))
            export.assert_not_called()
            notice.assert_not_called()
            self.assertEqual(target.read_bytes(), b'old design')
            review.return_value = QtWidgets.QDialog.Accepted
            self.assertFalse(export_fusion_archive(owner))
            export.assert_called_once()
            self.assertEqual(export.call_args.args[1], target)
            self.assertIn('destination changed', notice.call_args.args[2])
            self.assertEqual(target.read_bytes(), b'another application saved here')

    def test_f3d_export_failure_warns_without_reporting_success(self):
        with self.subTest(mode='base'):
            self.check_failure(self.owner(), 'UI.model.fusion_f3d.export_f3d')
        with self.subTest(mode='history'):
            self.check_failure(self.history_owner(), 'UI.model.f3d_history_writer.export_history_f3d')

    def check_failure(self, owner, writer):
        target = self.root / 'model.f3d'
        for error in (ValueError, RuntimeError, OSError):
            with self.subTest(error=error), \
                    patch('UI.main.fusion_archive_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                    patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')), \
                    patch(writer, side_effect=error('Export failed')), \
                    patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                    patch.object(owner, 'report_status', create=True) as status:
                self.assertFalse(export_fusion_archive(owner))
                notice.assert_called_once_with(owner, 'Autodesk Fusion', 'Export failed', warning=True)
                status.assert_not_called()
                self.assertFalse(target.exists())

    def test_f3z_requires_consent_and_shows_local_handoff(self):
        owner = self.owner()
        owner.shell_language = SimpleNamespace(locale='Russian', text=str)
        seen = []

        def choose(host, dialog):
            self.assertIs(host, owner)
            if isinstance(dialog, FusionArchiveDialog):
                dialog.format.setCurrentIndex(dialog.format.findData('f3z'))
                dialog.consent.click()
                dialog.prepare.click()
                return dialog.result()
            self.assertEqual(dialog.objectName(), 'fusionArchiveInstructions')
            seen.append(Path(dialog.findChild(QtWidgets.QLineEdit).text()))
            text = ' '.join(label.text() for label in dialog.findChildren(QtWidgets.QLabel))
            self.assertIn('Архив ещё не создан', text)
            self.assertIn('Scripts and Add-Ins', text)
            self.assertIn('File → Export', text)
            return QtWidgets.QDialog.Accepted

        with patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=choose), \
                patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', return_value=str(self.root)), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as save:
            self.assertTrue(export_fusion_archive(owner))
            save.assert_not_called()
        folder, = seen
        job = json.loads((folder / 'job.json').read_text('utf-8'))
        self.assertEqual(job['language'], 'ru')
        self.assertEqual(job['format'], 'f3z')
        self.assertIs(job['cloud_consent'], True)
        self.assertEqual(len(job['parts']), 2)

    def test_cancel_stale_source_missing_solid_and_busy_edit(self):
        owner = self.owner()

        def switch(*args, **kwargs):
            owner.documents.current = object()
            return str(self.root / 'model.f3d'), ''

        with patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                patch('UI.main.fusion_archive_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                patch('UI.model.fusion_f3d.export_f3d') as export, \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=('', '')) as choose:
            self.assertFalse(export_fusion_archive(owner))
            notice.assert_not_called()
            choose.side_effect = switch
            self.assertFalse(export_fusion_archive(owner))
            self.assertIn('model changed', notice.call_args.args[2])
            owner.action_manager.sketch_editing = True
            self.assertFalse(export_fusion_archive(owner))
            owner.action_manager.sketch_editing = False
            owner.action_manager.current_part = None
            self.assertFalse(export_fusion_archive(owner))
            self.assertEqual(choose.call_count, 2)
            export.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])
