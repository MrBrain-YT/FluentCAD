"""Native in-place preview and explicit same-file writeback for an external primitive."""

from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PySide6 import QtCore, QtWidgets

import test_external_component_edit as fixture
from test_external_component_reference import box, save
from UI.main.external_edit_in_place import ExternalInPlaceDialog
from UI.model.design_intent import PART_DESIGN
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import SourceChanged, begin_external_edit, save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def prism_source(distance, *, symmetric=False, measurement='half', hole=True, taper=0., opposite=None, parameters=None):
    plane = Feature.create('XY stock datum', 'datum_plane', {'origin': [0., 0., 2.]})
    entities = [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]
    if hole:
        entities.append({'type': 'circle', 'center': 'hole', 'radius': 1.})
    sketch = Feature.create('Reviewed outline', 'planar_sketch', {
        'entities': entities,
        'points': {'a': [-4., -3.], 'b': [4., -3.], 'c': [4., 3.], 'd': [-4., 3.], 'hole': [0., 0.]},
    }, plane.id)
    prefix = FeatureGraph([plane, sketch], {'depth': 4.} if parameters is None else parameters, design_intent=PART_DESIGN)
    preview = prefix.results[sketch.id]
    index = max(range(len(preview.profiles)), key=lambda i: preview.profiles[i].area)
    params = {'distance': distance, 'operation': 'new_body', 'offset': 1., 'taper': taper,
              'symmetric': symmetric, 'second_distance': opposite, 'extent': 'distance',
              'distance_measurement': measurement, 'profile_index': index, 'along_sketch_normal': True,
              'profile_count': len(preview.profiles), 'profile_key': preview.profile_keys[index]}
    if opposite is not None:
        params.update(second_extent='distance', second_taper=0.)
    extrusion = Feature.create('Root extrusion', 'extrude', params, sketch.id)
    source = prefix.inserting(2, [extrusion]).edit_body_material([0], {'name': 'Steel', 'density_kg_m3': 7850})
    return source, sketch, extrusion


class ExternalInPlaceModelTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'Source.fcad'
        self.step = box('Root stock', (3., 5., 7.), (1., 2., 3.))
        self.source = FeatureGraph([self.step]).edit_body_material([0], {'name': 'Steel', 'density_kg_m3': 7850})
        save_snapshot(self.path, self.source.latest_solid, [], [],
                      planes=[{'base': 'XZ', 'offset': 4.}], units='in', feature_graph=self.source,
                      visibility={'hidden_bodies': [], 'visible_planes': [0], 'visible_sketch': None})
        self.original = self.path.read_bytes()
        root = FeatureGraph([box('Unrelated body', (2., 3., 4.), (100, 0, 0))])
        self.parent, self.key = prepare_external_insert(root, read_external_revision(self.path),
                                                         (10., 20., 30.), (20., 30., 60.))

    def test_stage_then_save_updates_only_exact_source_and_keeps_pose(self):
        session = begin_external_edit(self.parent, self.key, self.path)
        self.assertEqual(session.units, 'in')
        self.assertEqual(session.fields, ('Length', 'Width', 'Height'))
        self.assertIsNone(session.stage((3., 5., 7.)))
        candidate = session.stage((9., 5., 7.))
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertAlmostEqual(candidate.graph.latest_solid.solids()[1].volume, 315.)
        original_assembly = self.parent.latest_solid.solids()
        edited = candidate.graph.latest_solid.solids()
        self.assertTrue(original_assembly[0].is_same(edited[0]))
        self.assertLess((edited[1].center() - original_assembly[1].center()).length, 1.e-9)
        self.assertEqual(candidate.graph.body_names[self.key], self.parent.body_names[self.key])
        save_reviewed_source(session, candidate)
        reloaded, _, _, planes, graph, history, visibility, units = load_snapshot(
            self.path, include_planes=True, include_feature_graph=True, include_graph_history=True,
            include_visibility=True, include_units=True)
        self.assertAlmostEqual(reloaded.volume, 315.)
        self.assertEqual(graph.body_names[self.step.id], self.source.body_names[self.step.id])
        self.assertEqual(graph.body_material(0), self.source.body_material(0))
        self.assertEqual(history['undo'], [self.source.to_data()])
        self.assertEqual(planes, [{'base': 'XZ', 'offset': 4.}])
        self.assertEqual(visibility['visible_planes'], [0])
        self.assertEqual(units, 'in')
        self.assertEqual(read_external_revision(self.path).revision, candidate.revision.revision)
        self.assertAlmostEqual(self.parent.latest_solid.solids()[1].volume, 105.)

    def test_edits_extrusion_depth_in_place_with_hole_pose_and_source_undo_preserved(self):
        for signed, symmetric, measurement, scale, label in (
                (-4., False, 'half', 1., 'Extrusion depth'),
                (4., True, 'half', 2., 'Symmetric half-length'),
                (4., True, 'whole', 1., 'Symmetric total length')):
            with self.subTest(signed=signed, symmetric=symmetric, measurement=measurement):
                source, sketch, extrusion = prism_source(signed, symmetric=symmetric, measurement=measurement)
                history_baseline = source.replacing(replace(extrusion, parameters={**extrusion.parameters,
                                                     'distance': math.copysign(3., signed)}))
                save_snapshot(self.path, source.latest_solid, [], [], units='cm', feature_graph=source,
                              graph_history={'undo': [history_baseline.to_data()], 'redo': []})
                original_bytes = self.path.read_bytes()
                neighbor = FeatureGraph([box('Assembly reference', (2., 3., 4.), (80., 0., 0.))])
                parent, key = prepare_external_insert(neighbor, read_external_revision(self.path),
                                                       (10., 20., 30.), (20., 45., 80.))
                session = begin_external_edit(parent, key, self.path)
                self.assertEqual(session.fields, (label,))
                self.assertEqual(session.dimensions, (4.,))
                self.assertEqual(session.units, 'cm')
                self.assertIsNone(session.stage((4.,)))
                reviewed = session.stage((9.,))
                self.assertEqual(self.path.read_bytes(), original_bytes)
                self.assertAlmostEqual(reviewed.revision.volume, (48. - math.pi) * scale * 9.)
                self.assertTrue(reviewed.graph.latest_solid.solids()[0].is_same(parent.latest_solid.solids()[0]))
                old, new = parent.feature_step(key), reviewed.graph.feature_step(key)
                for field in ('offset', 'angles', 'definition', 'occurrence'):
                    self.assertEqual(old.parameters[field], new.parameters[field])
                self.assertEqual(parent.body_names[key], reviewed.graph.body_names[key])

                save_reviewed_source(session, reviewed)
                current, _, _, reopened, history = load_snapshot(
                    self.path, include_feature_graph=True, include_graph_history=True)
                self.assertEqual(reopened.design_intent, PART_DESIGN)
                self.assertEqual(reopened.features[:2], source.features[:2])
                new_prism = reopened.feature_step(extrusion.id)
                self.assertEqual(new_prism.parameters, {**extrusion.parameters, 'distance': math.copysign(9., signed)})
                self.assertEqual(reopened.results[sketch.id].profile_keys, source.results[sketch.id].profile_keys)
                self.assertEqual(reopened.body_names[extrusion.id], source.body_names[extrusion.id])
                self.assertEqual(reopened.body_material(0), source.body_material(0))
                self.assertAlmostEqual(current.volume, reviewed.revision.volume)
                self.assertEqual(history['undo'], [history_baseline.to_data(), source.to_data()])
                self.assertAlmostEqual(parent.latest_solid.solids()[1].volume, (48. - math.pi) * scale * 4.)
                if signed < 0:
                    self.assertAlmostEqual(current.bounding_box().max.Z, 3.)
                    self.assertAlmostEqual(current.bounding_box().min.Z, -6.)

    def test_two_sided_extrusion_changes_only_the_reviewed_opposite_depth(self):
        graph, sketch, extrusion = prism_source(4., opposite=3.)
        save(self.path, graph)
        parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path), (9., 7., 2.), (0., 0., 0.))
        session = begin_external_edit(parent, key, self.path)
        self.assertEqual(session.fields, ('First extrusion depth', 'Opposite extrusion depth'))
        self.assertEqual(session.dimensions, (4., 3.))
        self.assertIsNone(session.stage((4., 3.)))
        old_shape = graph.latest_solid.bounding_box()
        old_file = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'finite'):
            session.stage((4., 0.))
        candidate = session.stage((4., 6.))
        self.assertEqual(self.path.read_bytes(), old_file)
        self.assertAlmostEqual(candidate.revision.volume, (48. - math.pi) * 10.)
        save_reviewed_source(session, candidate)
        current, _, _, reopened = load_snapshot(self.path, include_feature_graph=True)
        self.assertEqual(reopened.feature_step(extrusion.id).parameters,
                         {**extrusion.parameters, 'second_distance': 6.})
        self.assertEqual(reopened.feature_step(sketch.id), sketch)
        self.assertAlmostEqual(current.bounding_box().max.Z, old_shape.max.Z)
        self.assertAlmostEqual(current.bounding_box().min.Z, old_shape.min.Z - 3.)

    def test_unsupported_extrusion_laws_and_dependent_source_steps_do_not_stage(self):
        source, _, _ = prism_source(4., hole=False)
        cases = (
            (prism_source('depth*2', hole=False)[0], 'independent named'),
            (prism_source(4., hole=False, opposite='depth+1')[0], 'independent named'),
            (prism_source(4., hole=False, taper=2.)[0], 'untapered root Extrude'),
            (source.inserting(3, [Feature.create('Do not delete later datum', 'datum_plane', {})]),
             'other source operations'),
        )
        for graph, error in cases:
            with self.subTest(error=error):
                save(self.path, graph)
                data = self.path.read_bytes()
                parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                                       (0., 0., 0.), (0., 0., 0.))
                with self.assertRaisesRegex(ValueError, error):
                    begin_external_edit(parent, key, self.path)
                self.assertEqual(self.path.read_bytes(), data)

    def test_rejects_stale_bytes_write_failure_and_invalid_dimensions(self):
        session = begin_external_edit(self.parent, self.key, self.path)
        with self.assertRaisesRegex(ValueError, 'finite'):
            session.stage((1., float('nan'), 4.))
        candidate = session.stage((9., 5., 7.))
        with patch('UI.model.external_edit_in_place.os.replace', side_effect=PermissionError('not writable')):
            with self.assertRaises(PermissionError):
                save_reviewed_source(session, candidate)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(list(self.path.parent.glob('*.tmp')), [])
        other = self.source.replacing(replace(self.step, parameters={**self.step.parameters,
                                                                    'dimensions': [8., 5., 7.]}))
        save(self.path, other)
        newest = self.path.read_bytes()
        with self.assertRaises(SourceChanged):
            save_reviewed_source(session, candidate)
        self.assertEqual(self.path.read_bytes(), newest)
        with self.assertRaisesRegex(SourceChanged, 'exact pinned'):
            begin_external_edit(self.parent, self.key, self.path)

    def test_other_supported_primitives_keep_local_origin_and_volume(self):
        for primitive, old, new, expected in (
            ('cylinder', [2., 4.], [3., 4.], 36. * 3.141592653589793),
            ('sphere', [2.], [3.], 36. * 3.141592653589793),
        ):
            with self.subTest(primitive=primitive):
                step = Feature.create(primitive, 'primitive', {
                    'type': primitive, 'dimensions': old, 'position': [0., 0., 4.], 'operation': 'new_body',
                })
                save(self.path, FeatureGraph([step]))
                parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                                       (1., 0., 0.), (90., 0., 0.))
                session = begin_external_edit(parent, key, self.path)
                result = session.stage(new)
                self.assertAlmostEqual(result.revision.volume, expected)
                self.assertLess((result.graph.latest_solid.center() - parent.latest_solid.center()).length, 1.e-8)

    def test_mismatched_saved_geometry_and_expression_workflow_fail_closed(self):
        alternate = FeatureGraph([box('Wrong placement', (3., 5., 7.), (20., 0., 0.))])
        save_snapshot(self.path, alternate.latest_solid, [], [], feature_graph=self.source)
        parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                               (0., 0., 0.), (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'does not agree'):
            begin_external_edit(parent, key, self.path)
        expressed = self.source.replacing(replace(self.step, parameters={**self.step.parameters,
                                                                        'dimensions': ['3 mm', 5., 7.]}))
        save(self.path, expressed)
        parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                               (0., 0., 0.), (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'literal dimensions'):
            begin_external_edit(parent, key, self.path)

    def test_unsupported_attachment_and_later_assembly_step_fail_closed(self):
        tail = Feature.create('Later marker', 'datum_plane', {})
        parent = self.parent.inserting(len(self.parent.features), [tail])
        with self.assertRaisesRegex(ValueError, 'no later Timeline'):
            begin_external_edit(parent, self.key, self.path)
        with ZipFile(self.path, 'a') as archive:
            archive.writestr('unknown.bin', b'preserve me')
        revised, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path), (0, 0, 0), (0, 0, 0))
        with self.assertRaisesRegex(ValueError, 'unsupported snapshot attachments'):
            begin_external_edit(revised, key, self.path)


class NativeExternalInPlaceTest(TestCase):
    setUpClass = classmethod(fixture.NativeExternalEditTest.setUpClass.__func__)
    def setUp(self):
        fixture.NativeExternalEditTest.setUp(self)
        fixture.install_viewport_review_host(self.owner)
    action_names = fixture.NativeExternalEditTest.action_names

    def run_dialog(self, *, accept, replace_before_apply=False, lengths=((0, 9.),)):
        self.owner.documents.documents = []
        command = f'external_component:edit_in_place:{self.occurrence}'
        scene = self.manager.plotter
        seen = []

        def finish():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog, ExternalInPlaceDialog):
                seen.append(('missing', type(dialog)))
                if dialog is not None:
                    dialog.reject()
                return
            for index, value in lengths:
                dialog.inputs[index].setValue(value)
            dialog._preview()
            seen.append((dialog.save.isEnabled(), 'external-in-place-preview' in scene.actors,
                         'external-in-place-context' in scene.actors, scene.actors['main_part'].GetVisibility()))
            ghost = scene.actors['external-in-place-context']
            dialog.show_context.setChecked(False)
            seen.append((dialog.isWindow(), bool(ghost.GetVisibility()), self.manager.parametric_graph is self.graph))
            dialog.show_context.setChecked(True)
            if replace_before_apply:
                self.source.write_bytes(self.version.read_bytes())
            if accept and dialog.save.isEnabled():
                dialog.save.click()
            else:
                dialog.reject()

        # If preflight fails before the nested event loop, no timer remains
        # queued for another test's unrelated modal dialog.
        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(finish)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
                result = self.owner.run_browser_command(command)
        finally:
            timer.stop()
        self.assertEqual(seen, [(True, True, True, 0), (False, False, True)], self.owner.report_status.call_args_list)
        self.assertNotIn('external-in-place-preview', scene.actors)
        self.assertNotIn('external-in-place-context', scene.actors)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        return result

    def test_preview_cancel_then_accept_and_undo_only_parent(self):
        self.assertIn('Edit in Place…', self.action_names())
        original = self.source.read_bytes()
        part = self.manager.current_part
        self.assertFalse(self.run_dialog(accept=False))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertIs(self.manager.current_part, part)
        self.assertEqual(len(self.manager.graph_undo), 0)
        self.assertTrue(self.run_dialog(accept=True))
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 216.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, 216.)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 48.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, 216.)

    def test_native_in_place_panel_reviews_sketch_extrusion_and_is_atomic_on_cancel(self):
        source, sketch, extrusion = prism_source(4., opposite=3.)
        save(self.source, source)
        root = FeatureGraph([box('Neighbor', (2., 3., 5.), (60., 0., 0.))])
        self.graph, self.key = prepare_external_insert(root, read_external_revision(self.source),
                                                       (0., 20., 0.), (0., 0., 0.))
        self.occurrence = self.graph.feature_step(self.key).parameters['occurrence']
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        old_file = self.source.read_bytes()
        self.assertIn('Edit in Place…', self.action_names())
        self.assertFalse(self.run_dialog(accept=False, lengths=((1, 9.),)))
        self.assertEqual(self.source.read_bytes(), old_file)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertTrue(self.run_dialog(accept=True, lengths=((1, 9.),)))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, (48. - math.pi) * 13.)
        _, _, _, reopened = load_snapshot(self.source, include_feature_graph=True)
        self.assertEqual(reopened.feature_step(sketch.id), sketch)
        self.assertEqual(reopened.feature_step(extrusion.id).parameters['distance'], 4.)
        self.assertEqual(reopened.feature_step(extrusion.id).parameters['second_distance'], 9.)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, (48. - math.pi) * 7.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, (48. - math.pi) * 13.)

    def test_protects_source_changed_during_preview(self):
        self.assertFalse(self.run_dialog(accept=True, replace_before_apply=True))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertEqual(self.source.read_bytes(), self.version.read_bytes())
        self.assertIn('source changed', self.owner.report_status.call_args.args[0].lower())

    def test_nonfinal_install_after_a_good_source_write_is_reported(self):
        with patch.object(self.manager, 'install_parametric_graph', side_effect=RuntimeError('scene unavailable')):
            self.assertFalse(self.run_dialog(accept=True))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 48.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, 216.)
        self.assertIn('source was saved', self.owner.report_status.call_args.args[0])

    def test_rejects_already_open_source_tab(self):
        self.owner.documents.documents = [Mock(path=str(self.source))]
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
            self.assertFalse(self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}'))
        self.assertIn('Close the source document tab', self.owner.report_status.call_args.args[0])
