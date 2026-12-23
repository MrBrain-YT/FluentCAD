"""Join/Cut commits only the explicitly chosen root solid; previews show the delta."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.axial_open_wall import OPEN_AXIAL_WALL_MODE
from UI.model.axial_surface_wall import AXIAL_WALL_KIND
from UI.model.axial_wall_boolean import AXIAL_WALL_BOOLEAN_ARCHIVE, axial_wall_operation, axial_wall_preview
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, prepare_surface_extrusion_chain
from test_sheet_base_flange import archive_version


def wall_stock():
    target = Feature.create('Work piece', 'primitive', {
        'type': 'box', 'dimensions': [4., 2., 4.], 'position': [2.5, 0., 1.],
    })
    sibling = Feature.create('Untouched solid', 'primitive', {
        'type': 'box', 'dimensions': [3., 4., 5.], 'position': [25., 0., 0.],
    }, target.id)
    plane = Feature.create('Wall floor', 'datum_plane', {})
    sketch = Feature.create('Folded rim', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [6., 0.], 'c': [6., 4.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
    }, plane.id)
    root = FeatureGraph([target, sibling, plane, sketch], {'h': 6., 't': .5})
    native = root.results[sketch.id]
    chain = prepare_surface_extrusion_chain(native, [key for key, _ in native.projectable_curves])
    shell = Feature.create('Folded exact shell', 'extrude_surface', {
        'distance': 'h', SURFACE_EXTRUDE_CHAIN: chain,
    }, sketch.id)
    return root.inserting(len(root.features), [shell]), shell, sibling, target


class AxialWallBooleanTest(unittest.TestCase):
    def setup_step(self):
        root, shell, stock, primary = wall_stock()
        names = root.body_names[stock.id]
        self.assertEqual(names[0], f'body:{primary.id}')
        step = Feature.create('Cut a mitered relief', AXIAL_WALL_KIND, {'side': 'outward', 'thickness': 't',
                              'section': OPEN_AXIAL_WALL_MODE, 'base_id': stock.id, 'operation': 'cut',
                              'target_body': names[0]}, shell.id)
        return root, shell, stock, primary, step

    def test_cut_and_join_check_exact_changed_volume_and_leave_the_other_body_untouched(self):
        root, shell, base, _, step = self.setup_step()
        original = root.results[base.id]
        original_solid, other = original.solids()
        self.assertAlmostEqual(original_solid.volume, 32.)
        self.assertAlmostEqual(other.volume, 60.)
        self.assertEqual(feature_dependencies(step), {base.id, shell.id})
        cut = root.inserting(len(root.features), [step])
        current, unchanged = cut.latest_solid.solids()
        self.assertEqual(cut.body_names[step.id], cut.body_names[base.id])
        self.assertTrue(unchanged.is_same(other))
        self.assertIs(cut.results[shell.id], root.results[shell.id])
        point = cad.Vector(3., -.25, 1.)
        self.assertTrue(original_solid.is_inside(point))
        self.assertFalse(current.is_inside(point))
        self.assertAlmostEqual(current.volume, 26.)
        restored_wall = axial_wall_preview(cut.latest_solid, original, cut.body_names[base.id], step.parameters)
        self.assertAlmostEqual(restored_wall.volume, 6., places=6)
        self.assertTrue(restored_wall.is_inside(point))

        join = replace(step, parameters={**step.parameters, 'operation': 'join'})
        built = cut.replacing(join)
        first, rest = built.latest_solid.solids()
        self.assertAlmostEqual(first.volume, 57.5, places=6)
        self.assertTrue(rest.is_same(other))
        self.assertEqual(built.body_names[join.id], built.body_names[base.id])
        added = axial_wall_preview(built.latest_solid, original, built.body_names[base.id], join.parameters)
        self.assertAlmostEqual(added.volume, 25.5, places=6)
        self.assertFalse(added.is_inside(point))
        self.assertTrue(added.is_inside(cad.Vector(3., -.25, 4.)))

        with TemporaryDirectory() as folder:
            path, old = Path(folder, 'join.fcad'), Path(folder, 'downgrade.fcad')
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), AXIAL_WALL_BOOLEAN_ARCHIVE)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.feature_step(join.id), join)
            self.assertAlmostEqual(restored.latest_solid.solids()[0].volume, 57.5)
            with ZipFile(path) as source, ZipFile(old, 'w') as legacy:
                manifest = json.loads(source.read('manifest.json'))
                manifest['version'] = AXIAL_WALL_BOOLEAN_ARCHIVE - 1
                for name in source.namelist():
                    legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else source.read(name))
            with self.assertRaisesRegex(ValueError, 'surface .*archive'):
                load_snapshot(old)

    def test_disjoint_missing_split_and_all_removed_targets_fail_without_guessing(self):
        root, _, base, primary, step = self.setup_step()
        names = root.body_names[base.id]
        for settings, error in (({'target_body': names[1]}, 'positive volume'),
                                ({'target_body': 'body:missing'}, 'missing or ambiguous'),
                                ({'target_body': None}, 'named solid'),
                                ({'operation': 'intersect'}, 'named solid')):
            invalid = replace(step, parameters={**step.parameters, **settings})
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, error):
                root.inserting(len(root.features), [invalid])
        split = root.replacing(replace(primary, parameters={**primary.parameters, 'position': [2.5, 0., 2.]}))
        with self.assertRaisesRegex(ValueError, 'exactly one valid solid'):
            split.inserting(len(split.features), [step])
        buried = root.replacing(replace(primary, parameters={
            **primary.parameters, 'dimensions': [1., .2, 2.], 'position': [3., -.25, 1.],
        }))
        with self.assertRaisesRegex(ValueError, 'entire chosen solid'):
            buried.inserting(len(buried.features), [step])
        self.assertEqual(axial_wall_operation({'base_id': base.id, 'thickness': 1.}), ('new_body', None))
