"""Appearance colors survive a named assembly handoff and an exact STEP export."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import build123d as cad
from OCP.Quantity import Quantity_TOC_sRGB

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

from UI.model.body_appearance import edit_body_appearances
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.slicer_color_3mf import CORE, MATERIAL, MODEL_PART
from UI.model.slicer_handoff import export_slicer_step, export_slicer_transfer
from UI.model.snapshot import save_snapshot


CORE_NS = '{' + CORE + '}'
COLOR_NS = '{' + MATERIAL + '}'


def inspect_3mf(path):
    with ZipFile(path) as archive:
        members = archive.namelist()
        root = ET.fromstring(archive.read(MODEL_PART))
        config = (ET.fromstring(archive.read('Metadata/model_settings.config'))
                  if 'Metadata/model_settings.config' in members else None)
    resources = root.find(CORE_NS + 'resources')
    group_colors = {node.attrib['id']: node[0].attrib['color']
                    for node in resources.findall(COLOR_NS + 'colorgroup')}
    objects = resources.findall(CORE_NS + 'object')
    parts = {obj.attrib['id']: obj for obj in objects if obj.find(CORE_NS + 'mesh') is not None}
    return root, group_colors, parts, config


class SlicerColorHandoffTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_exact_step_preserves_names_and_srgb_including_black(self):
        first = cad.Pos(-8, 0, 0) * cad.Box(5, 6, 8)
        second = cad.Pos(8, 0, 0) * cad.Box(4, 6, 8)
        source = cad.Compound(children=[first, second])
        ids = ['left', 'right']
        colors = [{'body': ids[0], 'color': '#000000'}, {'body': ids[1], 'color': '#e8bd6b'}]
        labels = [{'id': ids[0], 'name': 'Black housing'}, {'id': ids[1], 'name': 'Gold terminal'}]
        step = export_slicer_step(solid=source, appearances=colors, labels=labels, body_ids=ids,
                                  export_root=self.directory)
        imported = cad.import_step(step)
        self.assertAlmostEqual(imported.volume, source.volume)
        actual = {}
        for body in imported.children:
            color = body.color.wrapped.GetRGB().Values(Quantity_TOC_sRGB)
            actual[body.label.replace('_', ' ')] = tuple(round(channel * 255) for channel in color)
        self.assertEqual(actual, {'Black housing': (0, 0, 0), 'Gold terminal': (232, 189, 107)})
        self.assertTrue(all(body.color is None for body in source.children))

    def test_saved_stable_colors_follow_body_identity_not_order(self):
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})
        second = Feature.create('Handle', 'primitive', {
            'type': 'box', 'dimensions': [3, 4, 5], 'position': [8, 0, 0],
        }, first.id)
        graph = FeatureGraph([first, second])
        graph.rebuild()
        part = graph.latest_solid
        bodies = list(part.solids())
        ids = graph.body_names[graph.latest_solid_id]
        appearance = edit_body_appearances([], bodies, ids, {0}, '#cc3322')
        appearance = edit_body_appearances(appearance, bodies, ids, {1}, '#2266aa')
        labels = [{'id': ids[0], 'name': 'Left piece'}, {'id': ids[1], 'name': 'Right piece'}]
        stored = cad.Compound(children=list(reversed(bodies)))
        project = self.directory / 'Parts.fcad'
        save_snapshot(project, stored, [], [], feature_graph=graph,
                      view={'body_appearances': appearance},
                      visibility={'hidden_bodies': [], 'visible_planes': [], 'visible_sketch': None,
                                  'body_labels': labels})
        original = project.read_bytes()
        path = export_slicer_transfer(project=project, vendor='bambu', export_root=self.directory)
        root, groups, parts, config = inspect_3mf(path)
        self.assertIsNone(config)
        self.assertEqual({obj.attrib['name']: groups[obj.attrib['pid']] for obj in parts.values()},
                         {'Left piece': '#CC3322', 'Right piece': '#2266AA'})
        item = root.find(f'./{CORE_NS}build/{CORE_NS}item')
        assembly = item.attrib['objectid']
        transform = [float(value) for value in item.attrib['transform'].split()]
        self.assertEqual(transform[:9], [1, 0, 0, 0, 1, 0, 0, 0, 1])
        vertices = [vertex for obj in parts.values() for vertex in obj.iter(CORE_NS + 'vertex')]
        for axis, offset, expected in zip(('x', 'y', 'z'), transform[9:], (35, 35, 0), strict=True):
            self.assertAlmostEqual(min(float(vertex.attrib[axis]) for vertex in vertices) + offset,
                                   expected, places=5)
        parent = root.find(f"./{CORE_NS}resources/{CORE_NS}object[@id='{assembly}']/{CORE_NS}components")
        self.assertEqual({component.attrib['objectid'] for component in parent}, set(parts))
        self.assertTrue(all(triangle.attrib['pid'] == obj.attrib['pid'] for obj in parts.values()
                            for triangle in obj.findall(f'./{CORE_NS}mesh/{CORE_NS}triangles/{CORE_NS}triangle')))
        self.assertEqual(project.read_bytes(), original)
        self.assertTrue(path.with_suffix('.stp').exists())
        importer = cad.Mesher()
        importer.model.QueryReader('3mf').ReadFromFile(str(path))
        self.assertEqual(importer.model.GetBuildItems().Count(), 1)
        self.assertEqual(importer.model.GetMeshObjects().Count(), 2)

    def test_linked_project_swatch_exports_current_body_rgb_not_face_override(self):
        from UI.main.body_coloring import BodyTopology
        from UI.model.appearance_palette import edit_appearance_asset, new_swatch_id, update_appearance_asset_links
        from UI.model.face_appearance import FaceAppearanceIndex

        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4, 5, 6]})
        graph = FeatureGraph([stock])
        graph.rebuild()
        part = graph.latest_solid
        bodies = list(part.solids())
        ids = graph.body_names[graph.latest_solid_id]
        body_id, face_id = new_swatch_id(), new_swatch_id()
        palette = edit_appearance_asset([], body_id, 'Body finish', '#cc3322', create=True)
        palette = edit_appearance_asset(palette, face_id, 'Face tint', '#339933', create=True)
        appearance = edit_body_appearances([], bodies, ids, {0}, '#cc3322', swatch=body_id)
        index = FaceAppearanceIndex(part, bodies, ids, BodyTopology.from_part(part, bodies).owners)
        faces = index.edit([], {0}, '#339933', swatch=face_id)
        palette = edit_appearance_asset(palette, body_id, 'Body finish', '#2255cc')
        appearance = update_appearance_asset_links(appearance, body_id, '#2255cc')
        project = self.directory / 'Linked.fcad'
        save_snapshot(project, part, [], [], feature_graph=graph,
                      view={'body_appearances': appearance, 'face_appearances': faces, 'appearance_palette': palette})
        output = export_slicer_transfer(project=project, vendor='bambu', export_root=self.directory)
        _, groups, parts, _ = inspect_3mf(output)
        self.assertEqual([groups[obj.attrib['pid']] for obj in parts.values()], ['#2255CC'])

    def test_outlet_demo_orca_has_all_fifteen_parts_and_eight_original_colors(self):
        from UI.model import slicer_handoff
        project = ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        with patch.object(slicer_handoff, 'describe_body', wraps=slicer_handoff.describe_body) as measured:
            path = export_slicer_transfer(project=project, vendor='orca', export_root=self.directory)
        self.assertEqual(measured.call_count, 15)
        self.assertTrue(path.name.endswith('.published.3mf'))
        root, colors, parts, config = inspect_3mf(path)
        self.assertEqual(len(parts), 15)
        self.assertEqual(set(colors.values()), {'#313A4B', '#ECE5D7', '#198E91', '#D59059',
                                               '#314C5B', '#1B202A', '#E8BD6B', '#A8B8C2'})
        material = json.loads(root.find(f"./{CORE_NS}metadata[@name='orca_published_material_keys']").text)
        self.assertEqual({entry['color'].upper() for entry in material}, set(colors.values()))
        self.assertTrue(all(entry['publish_color'] and not entry['publish_type'] and not entry['keys'] for entry in material))
        for item in config.findall('./object/part'):
            expected = parts[item.attrib['id']].attrib['pid']
            self.assertEqual(item.find("./metadata[@key='extruder']").attrib['value'], expected)
        with ZipFile(path) as archive:
            self.assertNotIn('Metadata/project_settings.config', archive.namelist())
            self.assertFalse(any(name.endswith('.gcode') for name in archive.namelist()))
        step = next(path.parent.glob('*.stp'))
        self.assertEqual(len(cad.import_step(step).solids()), 15)

    def test_plain_step_does_not_read_undo_geometry_or_apply_colors(self):
        from UI.model.body_visibility import describe_body
        from UI.model import snapshot
        body = cad.Box(2, 2, 2)
        source = self.directory / 'Colored body.fcad'
        save_snapshot(source, body, [cad.Box(1, 2, 2)] * 4, [],
                      view={'body_appearances': [{'body': describe_body(body), 'color': '#198e91'}]})
        with patch.object(snapshot, '_read_shape', wraps=snapshot._read_shape) as read_shape:
            out = export_slicer_transfer(project=source, mode='step', export_root=self.directory)
        self.assertEqual(read_shape.call_count, 1)
        self.assertEqual(out.suffix, '.stp')
        self.assertNotIn('COLOUR_RGB', out.read_text(encoding='ascii'))
        self.assertEqual(tuple(out.parent.iterdir()), (out,))

    def test_uncolored_body_stays_on_exact_step_workflow(self):
        part = cad.Box(2, 2, 2)
        path = export_slicer_transfer(solid=part, vendor='orca', export_root=self.directory)
        self.assertEqual(path.suffix, '.stp')
        self.assertEqual(list(path.parent.iterdir()), [path])
