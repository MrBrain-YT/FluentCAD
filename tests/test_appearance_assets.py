"""Separate named swatch identity, cached RGB compatibility, and file boundaries."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.appearance_favorites import AppearanceFavorites, validate_favorites
from UI.main.body_coloring import BodyTopology
from UI.model.appearance_palette import (
    edit_appearance_asset, new_swatch_id, remove_appearance_asset, replace_applied_color,
    unique_swatch_name, update_appearance_asset_links, validate_appearance_palette,
)
from UI.model.body_appearance import bind_legacy_body_appearances, edit_body_appearances, resolve_body_styles
from UI.model.body_visibility import describe_body
from UI.model.document_view import validate_document_view
from UI.model.face_appearance import FaceAppearanceIndex, replace_face_appearance_color
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_slicer_snapshot, load_snapshot, save_snapshot

RED = '#b63632'
BLUE = '#254afb'


class AppearanceAssetsTest(unittest.TestCase):
    def setUp(self):
        self.first, self.second = new_swatch_id(), new_swatch_id()
        self.assets = edit_appearance_asset([], self.first, 'Accent', RED, create=True)
        self.assets = edit_appearance_asset(self.assets, self.second, 'Accent copy', RED, create=True)

    def test_equal_rgb_swatches_are_independent_and_duplicate_names_fail(self):
        self.assertNotEqual(self.first, self.second)
        self.assertEqual([item['color'] for item in self.assets], [RED, RED])
        updated = edit_appearance_asset(self.assets, self.first, 'Primary', BLUE)
        self.assertEqual(updated[0], {'id': self.first, 'name': 'Primary', 'color': BLUE})
        self.assertEqual(updated[1], self.assets[1])
        with self.assertRaises(ValueError):
            edit_appearance_asset(updated, self.second, 'ｐＲＩＭＡＲＹ', RED)
        with self.assertRaises(ValueError):
            edit_appearance_asset(updated, self.first, 'Same ID', BLUE, create=True)
        with self.assertRaises(ValueError):
            validate_appearance_palette([*updated, {'id': self.first, 'name': 'Another', 'color': BLUE}])
        self.assertEqual(unique_swatch_name(self.assets, 'Accent', suffix=' copy'), 'Accent copy 2')
        self.assertEqual(len(unique_swatch_name([], 'X' * 48, suffix=' copy')), 48)

    def test_body_style_recolor_detach_and_opacity_preservation(self):
        bodies = [cad.Box(1, 2, 3), cad.Pos(9, 0, 0) * cad.Box(2, 2, 2), cad.Pos(18, 0, 0) * cad.Box(2, 2, 2)]
        names = ['linked', 'duplicate', 'literal']
        entries = edit_body_appearances([], bodies, names, {0}, RED, swatch=self.first)
        entries = edit_body_appearances(entries, bodies, names, {1}, RED, swatch=self.second)
        entries = edit_body_appearances(entries, bodies, names, {2}, RED)
        entries = edit_body_appearances(entries, bodies, names, {0}, opacity=45)
        recolored = update_appearance_asset_links(entries, self.first, BLUE)
        self.assertEqual(resolve_body_styles(recolored, bodies, names), {
            0: {'color': BLUE, 'opacity': 45, 'swatch': self.first},
            1: {'color': RED, 'swatch': self.second},
            2: {'color': RED},
        })
        self.assertEqual(resolve_body_styles(replace_applied_color(recolored, RED, '#223355'), bodies, names)[1],
                         {'color': RED, 'swatch': self.second})
        frozen = update_appearance_asset_links(recolored, self.first, None)
        self.assertEqual(resolve_body_styles(frozen, bodies, names)[0], {'color': BLUE, 'opacity': 45})
        reset = edit_body_appearances(recolored, bodies, names, {0}, None)
        self.assertEqual(resolve_body_styles(reset, bodies, names)[0], {'opacity': 45})

    def test_link_stays_with_legacy_color_only_until_explicitly_replaced(self):
        shape = cad.Box(3, 4, 5)
        old = {'body': describe_body(shape), 'color': RED, 'opacity': 75, 'swatch': self.first}
        named = {'body': 'new', 'color': RED}
        self.assertEqual(bind_legacy_body_appearances([old], [shape], ['new']),
                         [{'body': 'new', 'color': RED, 'opacity': 75, 'swatch': self.first}])
        self.assertEqual(bind_legacy_body_appearances([old, named], [shape], ['new']),
                         [{'body': 'new', 'color': RED, 'opacity': 75}])
        self.assertEqual(resolve_body_styles([old, named], [shape], ['new']), {0: {'color': RED, 'opacity': 75}})

    def test_v77_file_round_trip_keeps_current_body_rgb_for_slicer_and_separate_face(self):
        brick = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})
        graph = FeatureGraph([brick])
        graph.rebuild()
        part = graph.latest_solid
        bodies = list(part.solids())
        names = graph.body_names[brick.id]
        index = FaceAppearanceIndex(part, bodies, names, BodyTopology.from_part(part, bodies).owners)
        body = edit_body_appearances([], bodies, names, {0}, RED, swatch=self.first)
        face = index.edit([], {0}, RED, swatch=self.second)
        self.assertEqual(replace_face_appearance_color(face, RED, BLUE), face)
        self.assertEqual(index.resolve_styles(face)[0]['swatch'], self.second)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'linked.fcad'
            view = {'body_appearances': body, 'face_appearances': face, 'appearance_palette': self.assets}
            save_snapshot(path, part, [], [], feature_graph=graph, view=view)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 77)
            self.assertEqual(load_snapshot(path, include_view=True)[-1], validate_document_view(view))
            native, appearances, _, loaded = load_slicer_snapshot(path, include_appearance=True)
            self.assertAlmostEqual(native.volume, part.volume)
            self.assertEqual(appearances, body)
            self.assertEqual(loaded.latest_solid.volume, part.volume)
            palette = remove_appearance_asset(remove_appearance_asset(self.assets, self.first), self.second)
            view = {'body_appearances': update_appearance_asset_links(body, self.first, None),
                    'face_appearances': update_appearance_asset_links(face, self.second, None),
                    'appearance_palette': palette}
            save_snapshot(path, part, [], [], feature_graph=graph, view=view)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 76)

    def test_invalid_version_missing_swatch_or_stale_rgb_is_rejected(self):
        sample = {'body': 'root', 'color': RED, 'swatch': self.first}
        for entries, palettes in (
            ([sample], []), ([{**sample, 'color': BLUE}], self.assets),
            ([{'body': 'root', 'swatch': self.first, 'opacity': 50}], self.assets),
            ([{**sample, 'swatch': 'oops'}], self.assets),
        ):
            with self.subTest(entries=entries, palettes=palettes), self.assertRaises(ValueError):
                validate_document_view({'body_appearances': entries, 'appearance_palette': palettes})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'assets.fcad'
            forged = Path(tmp) / 'wrong.fcad'
            save_snapshot(path, cad.Box(2, 3, 4), [], [], view={'appearance_palette': self.assets})
            with zipfile.ZipFile(path) as archive:
                objects = {name: archive.read(name) for name in archive.namelist()}
            original = json.loads(objects['manifest.json'])
            for data in ({**original, 'version': 76},
                         {**original, 'view': {'body_appearances': [sample]}}, {**original, 'view': {}}):
                with zipfile.ZipFile(forged, 'w') as archive:
                    for key, blob in objects.items():
                        archive.writestr(key, json.dumps(data) if key == 'manifest.json' else blob)
                with self.assertRaises(ValueError):
                    load_snapshot(forged)

    def test_surface_finish_is_atomic_with_color_and_freezes_on_detach(self):
        finish = {'roughness': 24, 'metalness': 82}
        updated = {'roughness': 56, 'metalness': 3}
        bodies = [cad.Box(1, 2, 3), cad.Pos(9, 0, 0) * cad.Box(2, 2, 2)]
        names = ['left', 'right']
        palette = edit_appearance_asset(self.assets, self.first, 'Linked metal', RED, finish=finish)
        links = []
        for i, identity, settings in ((0, self.first, finish), (1, self.second, None)):
            links = edit_body_appearances(links, bodies, names, {i}, RED, swatch=identity, finish=settings)
        links = edit_body_appearances(links, bodies, names, {0}, opacity=45)
        validate_document_view({'appearance_palette': palette, 'body_appearances': links})
        changed = update_appearance_asset_links(links, self.first, RED, finish=updated)
        self.assertEqual(resolve_body_styles(changed, bodies, names), {
            0: {'color': RED, 'swatch': self.first, 'finish': updated, 'opacity': 45},
            1: {'color': RED, 'swatch': self.second},
        })
        with self.assertRaises(ValueError):
            validate_document_view({'appearance_palette': palette, 'body_appearances': changed})
        detached = update_appearance_asset_links(changed, self.first, None)
        self.assertEqual(resolve_body_styles(detached, bodies, names)[0],
                         {'color': RED, 'finish': updated, 'opacity': 45})
        reset = edit_body_appearances(detached, bodies, names, {0}, None)
        self.assertEqual(resolve_body_styles(reset, bodies, names)[0], {'opacity': 45})

    def test_v78_model_roundtrip_is_fail_closed_and_exports_same_body_rgb(self):
        brick = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})
        graph = FeatureGraph([brick])
        graph.rebuild()
        part = graph.latest_solid
        bodies, names = list(part.solids()), graph.body_names[brick.id]
        index = FaceAppearanceIndex(part, bodies, names, BodyTopology.from_part(part, bodies).owners)
        finish = {'roughness': 72, 'metalness': 10}
        palette = edit_appearance_asset(self.assets, self.first, 'Satin', RED, finish=finish)
        body = edit_body_appearances([], bodies, names, {0}, RED, swatch=self.first, finish=finish)
        face = index.edit([], {0}, BLUE, finish={'roughness': 4, 'metalness': 80})
        view = {'body_appearances': body, 'face_appearances': face, 'appearance_palette': palette}
        with tempfile.TemporaryDirectory() as root:
            path, forged = (Path(root) / name for name in ('v78.fcad', 'forged.fcad'))
            save_snapshot(path, part, [], [], feature_graph=graph, view=view)
            self.assertEqual(load_snapshot(path, include_view=True)[-1], validate_document_view(view))
            native, appearances, _, _ = load_slicer_snapshot(path, include_appearance=True)
            self.assertAlmostEqual(native.volume, part.volume)
            self.assertEqual(resolve_body_styles(appearances, bodies, names)[0]['color'], RED)
            with zipfile.ZipFile(path) as archive:
                entries = {key: archive.read(key) for key in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], 78)
            for data in (
                {**manifest, 'version': 77},
                {**manifest, 'view': {'appearance_palette': self.assets}},
                {**manifest, 'view': {**view, 'body_appearances': [{**body[0], 'finish': {'roughness': 0}}]}},
                {**manifest, 'view': {**view, 'body_appearances': [{**body[0], 'finish': face[0]['finish']}]}},
            ):
                with self.subTest(data=data), zipfile.ZipFile(forged, 'w') as archive:
                    for key, content in entries.items():
                        archive.writestr(key, json.dumps(data) if key == 'manifest.json' else content)
                with self.assertRaises(ValueError):
                    load_snapshot(forged)
                with self.assertRaises(ValueError):
                    load_slicer_snapshot(forged, include_appearance=True)

    def test_favorites_validation_is_bounded_and_never_exports_identity(self):
        with self.assertRaises(ValueError):
            validate_favorites(self.assets)
        with self.assertRaises(ValueError):
            validate_favorites([{'name': str(i), 'color': RED} for i in range(65)])
        with self.assertRaises(ValueError):
            validate_favorites([{'name': 'Red', 'color': RED}, {'name': 'ＲＥＤ', 'color': RED}])
        self.assertEqual(AppearanceFavorites(None).load(), [])
