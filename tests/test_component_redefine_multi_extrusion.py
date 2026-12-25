"""One native multiprofile extrusion keeps all its exact assigned body slots."""
from dataclasses import replace
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore

from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.component_graph import active_component_creation, component_occurrence_projection
from UI.model.component_sketch_scope import check_component_sketch_redefinition
from UI.model.extrude_component import extrude_into_active_component
from UI.model.feature_graph import Feature
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import redefine_sketch_plane, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_sketch_redefine_plane import fixture
import test_native_sketch_dimension_edit as native_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def design():
    graph, owner, foreign, target, _, _, sketch = fixture()
    graph.edit(sketch.id, parameters={
        **sketch.parameters, 'points': {'a': [3., 0.], 'b': [10., 0.]},
        'entities': [{'type': 'circle', 'center': 'a', 'radius': 1.},
                     {'type': 'circle', 'center': 'b', 'radius': 2.}],
    })
    return graph, owner, foreign, target, graph.feature_step(sketch.id)


def append_extrusion(graph, owner, sketch):
    source = graph.results[sketch.id]
    feature = Feature.create('Two component profiles extruded together', 'extrude', {
        'operation': 'new_body', 'distance': 2.5, 'base_id': graph.latest_solid_id,
        'profiles': [{'profile_key': key, 'profile_index': i, 'profile_count': len(source.profiles)}
                     for i, key in enumerate(source.profile_keys)],
    }, sketch.id)
    return extrude_into_active_component(graph, feature, owner), feature


class RedefineOwnedMultiExtrusionTest(TestCase):
    def test_advance_later_owned_datum_and_move_two_bodies_with_exact_material_slots(self):
        from UI.model.component_datum_scope import authored_local_datum

        graph, owner, foreign, _, sketch = design()
        graph, feature = append_extrusion(graph, owner, sketch)
        later = Feature.create('Plane installed after both bodies', 'datum_plane',
                               authored_local_datum(graph, owner, 'datum_plane', [0., 0., 5.], 'XY'))
        graph = graph.inserting(len(graph.features), [later])
        graph = graph.edit_body_material([len(graph.latest_solid.solids()) - 2],
                                         {'name': 'Brass', 'density_kg_m3': 8500.})
        graph = graph.edit_body_material([len(graph.latest_solid.solids()) - 1],
                                         {'name': 'Aluminium', 'density_kg_m3': 2700.})
        plan = redefine_sketch_plane_from_later_datum(graph, sketch.id, later.id, component_occurrence=owner)
        changed = plan.graph
        self.assertEqual(plan.extrusions, (feature.name,))
        self.assertEqual(changed.body_names, graph.body_names)
        self.assertEqual(changed.to_data()['body_materials'], graph.to_data()['body_materials'])
        self.assertEqual(component_occurrence_projection(changed), component_occurrence_projection(graph))
        self.assertTrue(check_component_sketch_redefinition(graph, changed, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, changed, sketch.id, foreign))
        original, moved = graph.latest_solid.solids(), changed.latest_solid.solids()
        self.assertEqual(plan.owned_consumer_bodies, ((feature.id, len(original) - 2), (feature.id, len(original) - 1)))
        for a, b in zip(original[:-2], moved[:-2], strict=True):
            self.assertTrue(a.wrapped.IsSame(b.wrapped))
        self.assertEqual(sorted(round(part.volume / pi, 6) for part in moved[-2:]), [2.5, 10.])
        for a, b in zip(original[-2:], moved[-2:], strict=True):
            self.assertAlmostEqual(a.volume, b.volume)
            np.testing.assert_allclose(tuple(b.center() - a.center()), [0., 0., 5.], atol=1.e-8)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'Two named component bodies after Redefine.fcad')
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), changed.to_data())
            self.assertEqual(reopened.body_material(len(moved) - 2)['name'], 'Brass')
            self.assertEqual(reopened.body_material(len(moved) - 1)['name'], 'Aluminium')
            with ZipFile(path) as archive:
                entries = {item: archive.read(item) for item in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], 632)
            manifest['version'] = 631
            entries['manifest.json'] = json.dumps(manifest)
            legacy = path.with_name('Unsupported old reader version.fcad')
            with ZipFile(legacy, 'w') as archive:
                for key, payload in entries.items():
                    archive.writestr(key, payload)
            with self.assertRaisesRegex(ValueError, 'archive version'):
                load_snapshot(legacy, include_feature_graph=True)


    def test_refuses_partial_or_mixed_ownership_atomically(self):
        graph, owner, foreign, target, sketch = design()
        built, _ = append_extrusion(graph, owner, sketch)
        assignment = built.features[-1]
        for case in ({'body_ids': assignment.parameters['body_ids'][:1]},
                     {'destination': active_component_creation(graph, foreign)[0]}):
            with self.subTest(case=case):
                unsafe = built.replacing(replace(assignment, parameters={**assignment.parameters, **case}))
                original = unsafe.to_data()
                with self.assertRaisesRegex(ValueError, 'downstream consumers'):
                    redefine_sketch_plane(unsafe, sketch.id, target.id, component_occurrence=owner)
                self.assertEqual(unsafe.to_data(), original)

    def test_touching_or_intersecting_profile_outputs_cannot_get_distinct_native_ids(self):
        import build123d as cad
        from UI.model.component_multi_profile_extrude import separate_extrusion_tools

        first = cad.Box(2., 2., 2.)
        for x in (1.25, 2.):
            with self.subTest(x=x), self.assertRaisesRegex(ValueError, 'touching or overlapping'):
                separate_extrusion_tools(None, (first, cad.Box(2., 2., 2.).moved(cad.Pos(x, 0., 0.))))
        independent = cad.Box(2., 2., 2.).moved(cad.Pos(2.5, 0., 0.))
        result = separate_extrusion_tools(None, (first, independent))
        self.assertTrue(result.solids()[0].wrapped.IsSame(first.solids()[0].wrapped))
        self.assertTrue(result.solids()[1].wrapped.IsSame(independent.solids()[0].wrapped))

    def test_native_extrude_review_then_redefine_overlays_both_and_undoes_only_once(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, _, target, sketch = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner
        manager.show_browser_sketch(sketch.id)
        selected = tuple(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == sketch.id)
        self.assertEqual(len(selected), 2)
        manager.selected_profile_indices = list(selected)
        manager._refresh_profile_selection()
        dialog = ExtrudeDialog(manager, selected, allow_active_component=True)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog.distance.setValue(2.5)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(len(dialog.result_shape.solids()), len(graph.latest_solid.solids()) + 2)
        feature_id = manager.commit_parametric_extrusion(selected, 2.5, **dialog.feature_options())
        dialog.reject()
        original = manager.parametric_graph
        self.assertEqual(len(original.feature_step(feature_id).parameters['profiles']), 2)
        self.assertEqual(len(original.features[-1].parameters['body_ids']), 2)
        errors = []

        def choose():
            review = view.panel_inputs.active_dialog
            try:
                review.plane.setCurrentIndex(review.plane.findData(target.id))
                self.assertTrue(review.confirm.isEnabled(), review.review_label.text())
                self.assertIn(review.translate('Moving bodies in this component: {count}.').format(count=2),
                              review.review_label.text())
                planned = review.plan
                self.assertEqual(len(planned.owned_consumer_bodies), 2)
                wire = _terminal_placement_geometry(planned)
                self.assertIsNotNone(wire)
                for identity, index in planned.owned_consumer_bodies:
                    bounds = planned.graph.results[identity].solids()[index].bounding_box()
                    low, high = np.array(tuple(bounds.min)) - .001, np.array(tuple(bounds.max)) + .001
                    self.assertTrue(np.any(np.all((wire.points >= low) & (wire.points <= high), axis=1)))
                self.assertIs(manager.parametric_graph, original)
                review.confirm.click()
            except Exception as error:
                errors.append(error)
                review.reject()

        count = len(manager.graph_undo)
        QtCore.QTimer.singleShot(0, choose)
        result = view.redefine_project_sketch_plane(sketch.id)
        if errors:
            raise errors[0]
        self.assertTrue(result)
        self.assertEqual(len(manager.graph_undo), count + 1)
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
