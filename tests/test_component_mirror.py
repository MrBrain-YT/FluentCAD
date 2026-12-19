"""Mirror Component revalidates ownership and produces exact separate solids."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import component_occurrence_projection, create_components_from_bodies
from UI.model.component_mirror import (component_mirror_face_support, component_mirror_members,
                                      edit_component_mirror, prepare_component_mirror)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.parts_list import assembly_parts_list
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_definition_properties import stock
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version


YZ = {'kind': 'world', 'plane': 'YZ'}


def source_design():
    graph, (key,) = create_components_from_bodies(stock(), [(0, 'Source plate')])
    identity = graph.body_names[graph.latest_solid_id][2]
    assigned = Feature.create('Attach ball', 'component_assign', {'body_ids': [identity], 'destination': key},
                              graph.latest_solid_id)
    graph = graph.inserting(len(graph.features), [assigned])
    source = component_occurrence_projection(graph)[0][key].occurrence.identity
    return graph, key, source, assigned


class ComponentMirrorModelTest(unittest.TestCase):
    def test_exact_reflected_part_new_definition_source_cache_and_archive(self):
        graph, key, occurrence, _ = source_design()
        for solid in graph.latest_solid.solids():
            b123d_to_pro_mesh(solid)
        original = graph.latest_solid.solids()
        cache = tuple(_brep(body) for body in original)
        mirror, identity = prepare_component_mirror(graph, occurrence, 'Opposite plate', YZ, 100.)
        records, _, owners = component_occurrence_projection(mirror)
        self.assertNotEqual(records[identity].definition.identity, records[key].definition.identity)
        self.assertEqual(records[identity].definition.name, 'Opposite plate')
        feature = mirror.feature_step(identity)
        original_names = graph.body_names[graph.latest_solid_id]
        native = mirror.latest_solid.solids()
        self.assertEqual(feature_dependencies(feature), {key, graph.latest_solid_id})
        for i, body in enumerate(native[:3]):
            self.assertTrue(body.is_same(original[i]))
            self.assertEqual(_brep(body), cache[i])
        copies = component_mirror_members(feature)
        for mirrored, name, source_name in zip(native[3:], copies, feature.parameters['members'], strict=True):
            original_body = native[original_names.index(source_name)]
            self.assertAlmostEqual(mirrored.volume, original_body.volume)
            self.assertAlmostEqual(mirrored.center().X, 200. - original_body.center().X)
            self.assertAlmostEqual(mirrored.center().Y, original_body.center().Y)
            self.assertFalse(mirrored.wrapped.IsPartner(original_body.wrapped))
            self.assertEqual(owners[name], records[identity].occurrence.identity)
        self.assertEqual({row.name: row.solid_bodies for row in assembly_parts_list(mirror).rows},
                         {'Source plate': 2, 'Opposite plate': 2})
        seed = graph.features[0]
        updated = mirror.replacing(replace(seed, parameters={**seed.parameters, 'dimensions': [7, 4, 6]}))
        self.assertEqual(component_mirror_members(updated.feature_step(identity)), copies)
        self.assertGreater(updated.latest_solid.volume, mirror.latest_solid.volume)
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'mirrored.fcad'
            save_snapshot(path, updated.latest_solid, [], [], feature_graph=updated)
            self.assertEqual(archive_version(path), 215)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), updated.to_data())
        self.assertEqual(reopened.body_names[reopened.latest_solid_id], updated.body_names[updated.latest_solid_id])

    def test_upstream_membership_change_suppresses_entire_mirror_not_just_assignments(self):
        graph, _, occurrence, assigned = source_design()
        mirror, identity = prepare_component_mirror(graph, occurrence, 'Opposite plate', YZ, 100.)
        unavailable = mirror.replacing(replace(assigned, suppressed=True))
        self.assertIn('membership changed', unavailable.blocked[identity])
        self.assertEqual(len(unavailable.latest_solid.solids()), 3)
        self.assertNotIn(identity, component_occurrence_projection(unavailable)[0])
        self.assertEqual(mirror.with_suppression([identity], True).latest_solid_id, graph.latest_solid_id)
        with self.assertRaisesRegex(ValueError, 'overlaps another body'):
            prepare_component_mirror(graph, occurrence, 'Overlapping', YZ, 0.)

    def test_saved_construction_plane_is_a_dependency_and_suppression_blocks_copy(self):
        graph, _, occurrence, _ = source_design()
        datum = Feature.create('Mirror support', 'datum_plane',
                               {'origin': [100., 0., 0.], 'normal': [1., 0., 0.]})
        graph = graph.inserting(len(graph.features), [datum])
        mirrored, identity = prepare_component_mirror(
            graph, occurrence, 'Datum reflection', {'kind': 'plane', 'feature_id': datum.id}, 0.)
        self.assertIn(datum.id, feature_dependencies(mirrored.feature_step(identity)))
        blocked = mirrored.with_suppression([datum.id], True)
        self.assertNotIn(identity, blocked.results)
        self.assertIn(identity, blocked.blocked)
        self.assertEqual(len(blocked.latest_solid.solids()), 3)


    def test_face_reflection_keeps_body_local_reference_in_archive(self):
        graph, _, occurrence, _ = source_design()
        face_index = next(i for i, face in enumerate(graph.latest_solid.faces())
                          if face.geom_type == cad.GeomType.PLANE and face.normal_at().X > .9999)
        support = component_mirror_face_support(graph, face_index)
        plane_x = graph.latest_solid.faces()[face_index].center().X + 80.
        mirror, identity = prepare_component_mirror(graph, occurrence, 'Planar face reflection', support, 80.)
        feature = mirror.feature_step(identity)
        names = graph.body_names[graph.latest_solid_id]
        for source_name, reflected in zip(feature.parameters['members'], mirror.latest_solid.solids()[len(names):],
                                          strict=True):
            seed = graph.latest_solid.solids()[names.index(source_name)]
            self.assertAlmostEqual(reflected.center().X, 2. * plane_x - seed.center().X, places=6)
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'face-reflection.fcad'
            save_snapshot(path, mirror.latest_solid, [], [], feature_graph=mirror)
            self.assertEqual(archive_version(path), 215)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.feature_step(identity).parameters['support'], support)
        self.assertEqual(component_mirror_members(reopened.feature_step(identity)), component_mirror_members(feature))


    def test_edit_preserves_reflected_occurrence_and_body_ids(self):
        graph, _, occurrence, _ = source_design()
        mirror, identity = prepare_component_mirror(graph, occurrence, 'Before', YZ, 100.)
        before = mirror.feature_step(identity)
        edited, edited_id = edit_component_mirror(mirror, identity, 'After', YZ, 110.)
        self.assertEqual(edited_id, identity)
        after = edited.feature_step(identity)
        for key in ('definition', 'occurrence', 'original', 'members', 'source_definition'):
            self.assertEqual(after.parameters[key], before.parameters[key])
        self.assertEqual(component_mirror_members(after), component_mirror_members(before))
        for old, new in zip(mirror.latest_solid.solids()[3:], edited.latest_solid.solids()[3:], strict=True):
            self.assertAlmostEqual(new.center().X - old.center().X, 20., places=6)
        self.assertEqual(component_occurrence_projection(edited)[0][identity].definition.name, 'After')
        self.assertEqual(component_occurrence_projection(mirror)[0][identity].definition.name, 'Before')
        with self.assertRaisesRegex(ValueError, 'overlaps another body'):
            edit_component_mirror(mirror, identity, 'Reject', YZ, 0.)


class ComponentMirrorPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_preview_cancel_apply_and_timeline_edit(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_parts_list import host_viewport_forms

        graph, _, occurrence, _ = source_design()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        owner.plotter = scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        manager.install_parametric_graph(graph, reset_history=True)
        warnings = []
        owner.report_status = warnings.append
        observed = []

        def run(action, value, accept):
            def drive():
                dialog = owner.panel_inputs.active_dialog
                if dialog is None:
                    return
                try:
                    dialog.offset.setText(str(value))
                    dialog.update_preview()
                    observed.append((dialog.objectName(), dialog.parentWidget() is owner.operation_content,
                                     'component-mirror-copy-preview' in scene.actors))
                    if accept:
                        dialog.accept()
                finally:
                    if not accept or dialog.result() != QtWidgets.QDialog.Accepted:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            self.assertEqual(bool(action()), accept, warnings)
            self.assertEqual(observed[-1], ('componentMirror', True, True))
            self.assertNotIn('component-mirror-copy-preview', scene.actors)

        run(lambda: owner.open_mirror_component(occurrence), 100, False)
        self.assertIs(manager.parametric_graph, graph)
        run(lambda: owner.open_mirror_component(occurrence), 100, True)
        step = manager.parametric_graph.features[-1]
        run(lambda: owner.open_mirror_component(edit_id=step.id), 110, True)
        updated = manager.parametric_graph.feature_step(step.id)
        self.assertEqual(updated.parameters['offset'], 110.)
        self.assertEqual(updated.parameters['occurrence'], step.parameters['occurrence'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.feature_step(step.id).parameters['offset'], 100.)
