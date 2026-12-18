"""Orthographic drawing reconstruction specs on exact native CAD stock."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, view_bounds
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def stock():
    seed = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [20., 12., 8.]})
    graph = FeatureGraph([seed])
    return graph, seed, graph.body_names[seed.id][0]


class RewrittenOrthographicTest(unittest.TestCase):
    def test_base_size_projection_rebuild_and_snapshot(self):
        graph, seed, body = stock()
        base = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                              {'body_id': body, 'orientation': 'front', 'scale': '1:2'}, seed.id)
        graph = graph.inserting(1, [base])
        right = Feature.create('Right', DRAWING_PROJECTED_VIEW_KIND, {'placement': 'right', 'gap': 12.}, base.id)
        graph = graph.inserting(2, [right])
        self.assertIs(graph.latest_solid, graph.results[seed.id])
        front = graph.results[base.id]
        self.assertAlmostEqual(view_bounds(front)[1] - view_bounds(front)[0], 10.)
        view = graph.results[right.id]
        self.assertIs(view.parent, front)
        self.assertAlmostEqual(view.offset[0] + view_bounds(view.child)[0] - view_bounds(front)[1], 12.)
        duplicate = Feature.create('Duplicate', DRAWING_PROJECTED_VIEW_KIND, right.parameters, base.id)
        with self.assertRaisesRegex(ValueError, 'already has'):
            graph.inserting(3, [duplicate])
        resized = graph.replacing(replace(seed, parameters={**seed.parameters, 'dimensions': [35., 12., 8.]}))
        view = resized.results[base.id]
        self.assertAlmostEqual(view_bounds(view)[1] - view_bounds(view)[0], 17.5)
        with TemporaryDirectory() as location:
            path = Path(location) / 'drawing.fcad'
            save_snapshot(path, resized.latest_solid, [], [], feature_graph=resized)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), resized.to_data())
            self.assertEqual(view_bounds(reopened.results[base.id]), view_bounds(view))

    def test_select_and_review_any_subset_of_four_projection_directions(self):
        from types import SimpleNamespace
        from xml.etree import ElementTree as ET
        from PySide6 import QtCore, QtWidgets

        from UI.main.drawing_svg_dialog import DrawingSvgDialog
        from UI.model.drawing_projected_view import PLACEMENTS
        from UI.model.drawing_refresh import refreshed_drawing_results
        from UI.model.drawing_svg import NS, drawing_svg

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, seed, body = stock()
        base = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                              {'body_id': body, 'orientation': 'front', 'scale': '1:2'}, seed.id)
        children = [Feature.create(key, DRAWING_PROJECTED_VIEW_KIND, {'placement': key, 'gap': 12.}, base.id)
                    for key in PLACEMENTS]
        graph = graph.inserting(1, [base, *children])
        self.assertIs(graph.latest_solid, graph.results[seed.id])
        with self.assertRaisesRegex(ValueError, 'already has'):
            changed = graph.replacing(replace(children[0], parameters=children[1].parameters))
            blocked = [reason for key, reason in changed.blocked.items() if key in {child.id for child in children}]
            if blocked:
                raise ValueError(blocked[0])
        rebuilt = refreshed_drawing_results(graph)
        self.assertTrue(all(rebuilt[child.id].parent is rebuilt[base.id] for child in children))

        panel = DrawingSvgDialog(SimpleNamespace(window=None), graph, {'Front': base}, lambda: None, str)
        self.addCleanup(panel.deleteLater)
        self.assertFalse(panel.ok.isEnabled())
        self.assertEqual(panel.children.count(), 4)
        panel.children.item(1).setCheckState(QtCore.Qt.Unchecked)
        panel.preview_button.click()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        data, reviewed = panel.reviewed
        self.assertEqual(len(reviewed), 4)
        self.assertEqual(data, drawing_svg(graph.results[base.id],
                                           [graph.results[c.id] for i, c in enumerate(children) if i != 1]))
        svg = ET.fromstring(data)
        for i, key in enumerate(PLACEMENTS):
            layer = svg.find(f".//s:g[@id='projected-{key}']", NS)
            self.assertEqual(layer is None, i == 1)
        panel.children.item(1).setCheckState(QtCore.Qt.Checked)
        self.assertIsNone(panel.reviewed)
        self.assertFalse(panel.ok.isEnabled())
        self.assertIsNotNone(app)

    def test_reads_earlier_single_and_multiple_projection_archive_versions(self):
        import json
        import zipfile
        from UI.model.drawing_svg import drawing_svg

        graph, seed, body = stock()
        base = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                              {'body_id': body, 'orientation': 'front', 'scale': '1:2'}, seed.id)
        children = [Feature.create(pos, DRAWING_PROJECTED_VIEW_KIND, {'placement': pos, 'gap': 12.}, base.id)
                    for pos in ('left', 'right')]
        with TemporaryDirectory() as location:
            tmp = Path(location)
            for count, legacy in ((1, 82), (2, 98)):
                with self.subTest(version=legacy):
                    model = graph.inserting(1, [base, *children[:count]])
                    current = tmp / f'current{count}.fcad'
                    save_snapshot(current, model.latest_solid, [], [], feature_graph=model)
                    with zipfile.ZipFile(current) as archive:
                        payload = {name: archive.read(name) for name in archive.namelist()}
                    manifest = json.loads(payload['manifest.json'])
                    self.assertEqual(manifest['version'], 144)
                    def write_legacy(version):
                        file = tmp / f'legacy-{count}-{version}.fcad'
                        payload['manifest.json'] = json.dumps({**manifest, 'version': version})
                        with zipfile.ZipFile(file, 'w') as archive:
                            for name, data in payload.items():
                                archive.writestr(name, data)
                        return file
                    reopened = load_snapshot(write_legacy(legacy), include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), model.to_data())
                    def svg(candidate):
                        return drawing_svg(candidate.results[base.id], tuple(candidate.results[f.id] for f in children[:count]))
                    self.assertEqual(svg(reopened), svg(model))
                    with self.assertRaisesRegex(ValueError, 'legacy orthographic drawing data version'):
                        load_snapshot(write_legacy(98 if legacy == 82 else 82), include_feature_graph=True)
