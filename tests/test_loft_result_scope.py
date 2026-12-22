"""Reviewed booleans and one-step component ownership for Loft."""
import math
import unittest
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.loft_dialog import LoftDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.pipe_component import install_component_result


def model_and_sections(*, rectangular=False):
    first = cad.Box(6., 6., 2.).translate((0., 0., 3.))
    second = first.translate((0., 0., 4.))
    remote = first.translate((20., 0., 0.))
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([first, second, remote]))})
    features, sections = [stock], []
    for z in (0., 10.):
        datum = Feature.create(f'Plane {z}', 'datum_plane', {'origin': [0., 0., z]})
        params = ({'points': {'a': [-1., -1.], 'b': [1., -1.], 'c': [1., 1.], 'd': [-1., 1.]},
                   'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]}
                  if rectangular else {'points': {'o': [0., 0.]},
                   'entities': [{'type': 'circle', 'center': 'o', 'radius': 1.}]})
        sketch = Feature.create(f'Rim {z}', 'planar_sketch', params, datum.id)
        sections.append(sketch)
        features.extend((datum, sketch))
    return FeatureGraph(features), stock, sections


def model_options(stock, sections):
    return {'base_id': stock.id, 'sections': [
        {'sketch_id': section.id, 'profile_index': 0} for section in sections]}


class LoftResultScopeTest(unittest.TestCase):
    def test_scoped_booleans_leave_other_native_breps_and_names_untouched(self):
        graph, stock, sections = model_and_sections()
        names = graph.body_names[stock.id]
        old = graph.latest_solid.solids()
        for op, volume in (('cut', 72. - 2 * math.pi), ('intersect', 2 * math.pi)):
            step = Feature.create('Reviewed Loft', 'loft', {**model_options(stock, sections),
                'operation': op, 'loft_body_scope': {'mode': 'keep', 'bodies': [names[0]]}})
            built = graph.inserting(len(graph.features), [step])
            result = built.latest_solid.solids()
            self.assertEqual(built.reviewed_touched[step.id], (names[0],))
            self.assertEqual(built.body_names[step.id], names)
            self.assertAlmostEqual(result[0].volume, volume, places=7)
            self.assertTrue(result[1].is_same(old[1]))
            self.assertTrue(result[2].is_same(old[2]))
        legacy = Feature.create('Legacy Loft', 'loft', {**model_options(stock, sections), 'operation': 'cut'})
        replayed = graph.inserting(len(graph.features), [legacy])
        self.assertAlmostEqual(replayed.latest_solid.volume, 216. - 4 * math.pi, places=7)
        self.assertEqual(replayed.reviewed_touched, {})

    def test_new_component_and_active_occurrence_both_own_only_new_loft_body(self):
        graph, stock, sections = model_and_sections()
        step = Feature.create('First Loft', 'loft', {**model_options(stock, sections), 'operation': 'new_body'})
        owned = install_component_result(graph, step, create_name='Duct')
        component, assignment = owned.features[-2:]
        records, owners = component_projection(owned)
        record = records[component.id]
        self.assertEqual(record.definition.name, 'Duct')
        self.assertEqual(assignment.input_id, step.id)
        self.assertEqual(owners, {f'body:{step.id}': record.definition.identity})
        for before, after in zip(graph.latest_solid.solids(), owned.latest_solid.solids()):
            self.assertTrue(before.is_same(after))
        second = Feature.create('Second Loft', 'loft', {
            **model_options(stock, sections), 'base_id': owned.latest_solid_id, 'operation': 'new_body'})
        result = install_component_result(owned, second, occurrence=record.occurrence.identity)
        _, owners = component_projection(result)
        self.assertEqual(owners, {f'body:{step.id}': record.definition.identity,
                                  f'body:{second.id}': record.definition.identity})

    def test_auto_freezes_touched_visible_ids_and_keep_uses_previous_scope(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sections = model_and_sections()
        first, second, remote = graph.body_names[stock.id]
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(section.id, 0) for section in sections], [])):
            dialog = LoftDialog(manager, hidden_body_ids=(second,))
        self.addCleanup(dialog.deleteLater)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        chosen = dialog.candidate.features[-1]
        self.assertEqual(chosen.parameters['loft_body_scope'], {'mode': 'auto', 'bodies': [first]})
        self.assertFalse(plotter.actors['main_part'].GetVisibility())
        dialog.update_body_visibility((first,))
        self.assertEqual(dialog.candidate.features[-1].parameters['loft_body_scope']['bodies'], [second])
        dialog.update_body_visibility((first, second, remote))
        self.assertFalse(dialog.ok.isEnabled())
        self.assertTrue(plotter.actors['main_part'].GetVisibility())
        dialog.reject()
        saved = graph.inserting(len(graph.features), [chosen])
        manager.install_parametric_graph(saved, record=False)
        edit = LoftDialog(manager, feature_id=chosen.id, hidden_body_ids=(first,))
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        self.assertEqual(edit.candidate.features[-1].parameters['loft_body_scope'], {'mode': 'keep', 'bodies': [first]})
        edit.scope_mode.setCurrentIndex(edit.scope_mode.findData('auto'))
        self.assertEqual(edit.candidate.features[-1].parameters['loft_body_scope']['bodies'], [second])
        edit.reject()
        self.assertIs(manager.parametric_graph, saved)
        app.processEvents()

    def test_root_component_and_native_analysis_live_preview_are_transactional(self):
        from UI.model.curvature_mesh import CURVATURE

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sections = model_and_sections(rectangular=True)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(section.id, 0) for section in sections], [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_component'))
        dialog.component_name.setText('Loft duct')
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        candidate = dialog.candidate
        feature, component, assignment = candidate.features[-3:]
        records, owners = component_projection(candidate)
        self.assertEqual(records[component.id].definition.name, 'Loft duct')
        self.assertEqual(owners, {f'body:{feature.id}': records[component.id].definition.identity})
        self.assertEqual(assignment.input_id, feature.id)
        # Analysis is scoped to the same candidate and does not add a graph step.
        analysis = dialog.preview_analysis
        preview = dialog.preview
        analysis.mode.setCurrentIndex(analysis.mode.findData('zebra'))
        self.assertGreater(preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        analysis.mode.setCurrentIndex(analysis.mode.findData('curvature'))
        differential = analysis.inspection.mesh.point_data[CURVATURE]
        self.assertTrue(any(row[3] for row in differential))
        analysis.mode.setCurrentIndex(analysis.mode.findData('isocurves'))
        analysis.inspection.face_index = next(i for i, face in enumerate(analysis.inspection.source.faces())
                                              if face.geom_type == cad.GeomType.PLANE
                                              and abs(face.normal_at().Z) > .99)
        analysis.refresh()
        self.assertEqual(len(analysis.inspection.iso_actors), 2, analysis.message.text())
        overlay = tuple(analysis.inspection.iso_actors)
        self.assertIs(dialog.candidate, candidate)
        dialog.reject()
        self.assertTrue(all(actor not in plotter.actors.values() for actor in (*overlay, preview)))
        self.assertIs(manager.parametric_graph, graph)
        app.processEvents()

    def test_preview_switch_restores_stock_but_keeps_reviewed_cut_and_clear_is_scoped(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sections = model_and_sections()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(section.id, 0) for section in sections], [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        actor = plotter.actors['main_part']
        self.assertFalse(actor.GetVisibility())
        preview, before = dialog.preview, dialog.candidate.features[-1].parameters
        dialog.preview_analysis.mode.setCurrentIndex(dialog.preview_analysis.mode.findData('zebra'))
        self.assertGreater(preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        dialog.show_preview.click()
        self.assertIsNone(dialog.preview)
        self.assertTrue(actor.GetVisibility())
        self.assertNotIn(preview, plotter.actors.values())
        self.assertEqual(preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        self.assertTrue(dialog.preview_analysis.isHidden())
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.candidate.features[-1].parameters, before)
        self.assertFalse(manager.graph_undo)
        self.assertIs(manager.parametric_graph, graph)
        dialog.show_preview.click()
        self.assertFalse(actor.GetVisibility())
        self.assertFalse(dialog.preview_analysis.isHidden())
        self.assertGreater(dialog.preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)

        dialog.clear_sections.click()
        self.assertFalse(dialog.clear_sections.isEnabled())
        self.assertFalse(dialog.sections)
        self.assertEqual(dialog.order.count(), 0)
        self.assertEqual(dialog.operation.currentData(), 'cut')
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        self.assertTrue(actor.GetVisibility())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertIs(manager.parametric_graph, graph)
        app.processEvents()

    def test_native_host_routes_loft_component_creation_and_active_body_to_graph(self):
        from unittest.mock import Mock
        import test_rendered_measure as fixture_module

        fixture_module.RenderedMeasureTest.setUpClass()
        fixture = fixture_module.RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        fixture.native.show(auto_close=False)
        graph, _stock, sections = model_and_sections()
        manager, host = fixture.manager, fixture.layout
        manager.install_parametric_graph(graph, record=False, reset_history=True)
        selections = [(section.id, 0) for section in sections]
        host.model_browser = Mock(hidden_bodies=set(), hidden_body_ids=set(), body_visibility_changed=None)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(selections, [])):
            dialog = LoftDialog(manager, host.window)
        host.show_scene_operation(dialog, dialog.windowTitle())
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_component'))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.accept()
        result = manager.parametric_graph
        self.assertIsNot(result, graph)
        new, component, _ = result.features[-3:]
        records, owners = component_projection(result)
        occurrence = records[component.id].occurrence.identity
        self.assertEqual(owners[f'body:{new.id}'], records[component.id].definition.identity)
        self.assertTrue(host.activate_component_context(occurrence))
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(selections, [])):
            active = LoftDialog(manager, host.window)
        host.show_scene_operation(active, active.windowTitle())
        self.assertEqual([active.operation.itemData(i) for i in range(active.operation.count())],
                         ['new_body', 'join', 'cut', 'intersect'])
        self.assertEqual(active.component_target.currentData()['body'], f'body:{new.id}')
        active.operation.setCurrentIndex(active.operation.findData('cut'))
        self.assertFalse(active.ok.isEnabled())
        self.assertIsNone(active.candidate)
        self.assertIn('owned by the active component', active.message.text())
        self.assertIs(manager.parametric_graph, result)
        active.operation.setCurrentIndex(active.operation.findData('new_body'))
        self.assertTrue(active.ok.isEnabled(), active.message.text())
        active.accept()
        result = manager.parametric_graph
        new = result.features[-2]
        _, owners = component_projection(result)
        self.assertEqual(owners[f'body:{new.id}'], records[component.id].definition.identity)
        self.assertEqual(manager.active_component_occurrence, occurrence)
        self.assertEqual(len(manager.graph_undo), 2)
