"""Source-level reconstruction regression specs (no application fixtures)."""
from xml.etree import ElementTree as ET
import unittest

from test_rewritten_orthographic_drawings import stock
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_detail_view import DRAWING_DETAIL_VIEW_KIND
from UI.model.drawing_refresh import refreshed_drawing_results
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND
from UI.model.drawing_svg import NS, drawing_svg
from UI.model.feature_graph import Feature


class RewrittenDrawingChildTest(unittest.TestCase):
    def test_section_and_detail_use_exact_geometry_and_export_separate_layers(self):
        graph, source, identity = stock()
        view = Feature.create('Base', DRAWING_BASE_VIEW_KIND, {
            'body_id': identity, 'orientation': 'front', 'scale': '1:2',
        }, source.id)
        graph = graph.inserting(1, [view])
        section = Feature.create('Section', DRAWING_SECTION_VIEW_KIND,
                                 {'axis': 'horizontal', 'station': 0., 'side': 1}, view.id)
        detail = Feature.create('Detail', DRAWING_DETAIL_VIEW_KIND,
                                {'x': 3., 'y': 1., 'radius': 2., 'scale': '2:1'}, view.id)
        graph = graph.inserting(2, [section, detail])
        updated = refreshed_drawing_results(graph)
        self.assertIsNot(updated[view.id], graph.results[view.id])
        self.assertIs(updated[section.id].parent, updated[view.id])
        self.assertTrue(updated[section.id].hatch)
        self.assertTrue(updated[detail.id].child.visible)
        sheet = ET.fromstring(drawing_svg(updated[view.id], (updated[section.id], updated[detail.id])))
        self.assertIsNotNone(sheet.find(".//s:g[@id='section-hatch']", NS))
        self.assertIsNotNone(sheet.find(".//s:circle[@id='detail-rim']", NS))
        self.assertIs(graph.latest_solid, graph.results[source.id])
