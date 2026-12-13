"""Edit ordinary associative offsets through the model and real viewport context."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_offset import change_sketch_offset_distance, offset_source_name
from UI.model.snapshot import load_snapshot, save_snapshot


def scene(*, closed=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    points = {'a': [-3., 0.], 'b': [3., 0.]}
    entity = {'type': 'line', 'points': ['a', 'b'], 'construction': True}
    if closed:
        points.update(c=[3., 4.], d=[-3., 4.])
        entity['points'] += ['c', 'd', 'a']
    source = [[offset_source_name(entity, i), False] for i in range(len(entity['points']) - 1)]
    params = {'points': points, 'entities': [entity],
              'offsets': [{'id': 'first', 'sources': source, 'closed': closed,
                           'join': 'auto', 'distance': 'gap' if closed else 1.}]}
    sketch = Feature.create('Sketch', 'planar_sketch', params, plane.id)
    graph = FeatureGraph([plane, sketch], {'gap': 1.})
    if closed:
        key, = graph.results[sketch.id].profile_keys
        solid = Feature.create('Extrusion', 'extrude', {'distance': 2., 'profile_key': key}, sketch.id)
        graph = FeatureGraph([*graph.features, solid], graph.parameters, previous=graph)
    return graph, sketch


def host_offset_editor(test, owner, manager):
    panels = []

    def show(panel):
        panel.session = manager.sketch_modifier
        panels.append(panel)
        test.addCleanup(panel.close)
        panel.show()

    def update():
        if panels and manager.sketch_modifier is None:
            panels[-1].hide()
            panels[-1].session = None

    owner.show_sketch_modifier_panel = show
    owner.update_tool_state = update
    return panels


class OrdinaryOffsetEditTest(unittest.TestCase):
    def test_formula_edit_rebuilds_existing_chain_and_downstream_solid(self):
        graph, sketch = scene(closed=True)
        changed = change_sketch_offset_distance(graph, sketch.id, 'first', 'gap + 1')
        old = graph.results[sketch.id]
        new = changed.results[sketch.id]
        offset = changed.features[1].parameters['offsets'][0]
        self.assertEqual(offset['distance'], 'gap + 1')
        self.assertEqual({k:v for k,v in offset.items() if k != 'distance'},
                         {k:v for k,v in graph.features[1].parameters['offsets'][0].items() if k != 'distance'})
        self.assertEqual([name for name, _ in old.offset_edges], [name for name, _ in new.offset_edges])
        self.assertEqual(old.profile_keys, new.profile_keys)
        self.assertAlmostEqual(graph.latest_solid.volume, 96.)
        self.assertAlmostEqual(changed.latest_solid.volume, 160.)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'offset.fcad'
            save_snapshot(filename, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), changed.to_data())
        self.assertAlmostEqual(reopened.latest_solid.volume, 160.)

    def test_noop_missing_and_collapsed_edit_never_change_input(self):
        graph, sketch = scene(closed=True)
        original = graph.to_data()
        self.assertIs(change_sketch_offset_distance(graph, sketch.id, 'first', 'gap'), graph)
        with self.assertRaisesRegex(ValueError, 'linked sketch offset'):
            change_sketch_offset_distance(graph, sketch.id, 'missing', 2.)
        for value in (0., -3., 'invalid_parameter'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                change_sketch_offset_distance(graph, sketch.id, 'first', value)
            self.assertEqual(graph.to_data(), original)

    def test_native_context_edits_signed_inches_undo_redo_and_cancel(self):
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.document_units = 'in'
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.report_status = manager.status_callback
        hover(0., 1.)
        self.assertEqual(manager.select_context_sketch_geometry(), ('offset', 'first'))
        panels = host_offset_editor(self, owner, manager)
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        action = menu.actions()[0]
        self.assertEqual(action.text(), 'Edit offset distance…')
        action.trigger()
        panel = panels[-1]
        self.assertEqual(panel.distance.accessibleName(), 'Signed distance (in):')
        self.assertAlmostEqual(float(panel.distance.text()), 1. / 25.4, places=10)
        panel.distance.setText('-0.1')
        panel.refresh()
        self.assertEqual(len(panel.session.preview), 1)
        actor, = panel.session.preview
        self.assertFalse(actor.GetPickable())
        panel.refresh()
        self.assertIs(panel.session.preview[0], actor)
        self.assertIs(manager.history_edit_graph, graph)
        panel.done_button.click()
        self.assertIs(manager.history_edit_graph, graph)
        self.assertIsNone(manager.sketch_modifier)

        action.trigger()
        panel = panels[-1]
        panel.distance.setText('bad_parameter')
        panel.refresh()
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(panel.session.preview, [])
        panel.distance.setText('-0.1')
        panel.refresh()
        self.assertTrue(panel.apply_button.isEnabled())
        panel.apply_button.click()
        self.assertIsNone(manager.sketch_modifier)
        changed = manager.history_edit_graph
        self.assertIsNot(changed, graph)
        ((identity, offset),) = changed.results[sketch.id].offset_edges
        self.assertEqual(identity, 'offset:first:0:0')
        self.assertAlmostEqual(offset.position_at(.5).Y, -2.54)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
