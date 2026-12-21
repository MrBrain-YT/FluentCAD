"""Native face identity, unambiguous matching and face appearance files."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.body_coloring import BodyTopology
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.face_appearance import FaceAppearanceIndex, validate_face_appearances
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mass_properties import MassInput, combined_mass, solid_integrals
from UI.model.reflection_environment import EnvironmentSettings
from UI.model.surface_analysis import SurfaceBook
from UI.model.snapshot import load_snapshot, save_snapshot

BLUE = '#334dc7'


def index(part, names):
    bodies = list(part.solids())
    return FaceAppearanceIndex(part, bodies, names, BodyTopology.from_part(part, bodies).owners)


def face_at(part, normal, *, x=None):
    return next(number for number, face in enumerate(part.faces())
                if face.geom_type == cad.GeomType.PLANE and tuple(face.normal_at()) == normal
                and (x is None or abs(face.center().X - x) < .001))


class FaceIdentityTest(unittest.TestCase):
    def test_pattern_only_is_versioned_independently_from_color(self):
        part = cad.Cylinder(3, 6)
        native = index(part, ['base'])
        top = face_at(part, (0, 0, 1))
        side = next(i for i, face in enumerate(part.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        pattern = {'kind': 'grid', 'pitch_mm': 2., 'angle_deg': 18., 'strength': 40}
        draft = native.edit_pattern([], {top}, pattern)
        self.assertEqual(native.resolve(draft), {})
        self.assertEqual(native.resolve_styles(draft)[top]['pattern'], pattern)
        painted = native.edit(draft, {top}, BLUE)
        self.assertEqual(native.edit(painted, {top}, None), draft)
        self.assertEqual(native.resolve(native.edit_pattern(painted, {top}, None)), {top: BLUE})
        self.assertEqual(native.edit_pattern(draft, {top}, None), [])
        mixed = native.resolve_styles(native.edit_pattern([], {top, side}, pattern))
        self.assertEqual(mixed[top]['pattern'], pattern)
        self.assertEqual(mixed[side]['pattern'], {**pattern, 'mapping': 'cylinder'})
        unsupported = cad.Sphere(5) - cad.Pos(1, 0, 0) * cad.Cylinder(1, 12)
        wall = next(i for i, face in enumerate(unsupported.faces()) if face.geom_type == cad.GeomType.SPHERE)
        with self.assertRaisesRegex(ValueError, 'flat or regular round face'):
            index(unsupported, ['bored sphere']).edit_pattern([], {wall}, pattern)
        with self.assertRaises(ValueError):
            validate_face_appearances([{**draft[0], 'finish': {'roughness': 1, 'metalness': 2}}])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pattern.fcad'
            save_snapshot(path, part, [], [], view={'face_appearances': draft})
            with zipfile.ZipFile(path) as archive:
                files = {key: archive.read(key) for key in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 79)
            restored, _, _, view = load_snapshot(path, include_view=True)
            self.assertEqual(view['face_appearances'], draft)
            self.assertEqual(index(restored, ['base']).resolve_styles(draft)[face_at(restored, (0, 0, 1))]['pattern'],
                             pattern)
            manifest['version'] = 78
            with zipfile.ZipFile(path, 'w') as archive:
                for key, data in files.items():
                    archive.writestr(key, json.dumps(manifest) if key == 'manifest.json' else data)
            with self.assertRaisesRegex(ValueError, 'pattern data version'):
                load_snapshot(path)

    def test_reordering_and_whole_body_rigid_location_preserve_only_owner_face(self):
        base = cad.Box(4, 5, 6)
        other = cad.Pos(16, 0, 0) * cad.Box(4, 5, 6)
        part = cad.Compound([base, other])
        before = index(part, ['base', 'other'])
        first = face_at(part, (0, 0, 1), x=0)
        paint = before.edit([], {first}, BLUE.upper())
        self.assertEqual(before.resolve(paint), {first: BLUE})
        self.assertEqual(before.edit(paint, {first}, BLUE), paint)
        self.assertEqual(before.edit(paint, {first}, None), [])
        pose = cad.Location((8, -3, 2), (31, -23, 12))
        moved = base.moved(pose)
        rebuilt = cad.Compound([other, moved])
        expected = next(i for i, face in enumerate(rebuilt.faces())
                        if face.is_same(list(base.faces())[first].moved(pose)))
        after = index(rebuilt, ['other', 'base'])
        self.assertEqual(after.resolve(paint), {expected: BLUE})
        self.assertEqual(index(rebuilt, ['base', 'base']).resolve(paint), {})
        self.assertEqual(index(rebuilt, ['other', 'renamed']).resolve(paint), {})

    def test_face_trim_change_is_not_retargeted_but_unchanged_back_face_survives(self):
        box = cad.Box(6, 8, 8)
        before = index(box, ['base'])
        top = face_at(box, (0, 0, 1))
        base = face_at(box, (0, 0, -1))
        paint = before.edit([], {top, base}, BLUE)
        holed = box - cad.Pos(0, 0, 4) * cad.Cylinder(1, 3)
        after = index(holed, ['base'])
        self.assertEqual(after.resolve(paint), {face_at(holed, (0, 0, -1)): BLUE})
        self.assertEqual(before.resolve(paint), {top: BLUE, base: BLUE})
        # A fully analytic planar face with an inner circular wire is supported.
        holed_top = face_at(holed, (0, 0, 1), x=0)
        holed_color = after.edit([], {holed_top}, BLUE)
        self.assertEqual(after.resolve(holed_color), {holed_top: BLUE})
        self.assertEqual(before.resolve(holed_color), {})

    def test_parallel_face_after_shrinking_bounds_does_not_inherit_override(self):
        original = cad.Box(6, 8, 8)
        old = index(original, ['body'])
        edge_face = face_at(original, (-1, 0, 0))
        paint = old.edit([], {edge_face}, BLUE)
        cut = original - cad.Pos(-3, 0, 0) * cad.Box(4, 10, 10)
        new_face = face_at(cut, (-1, 0, 0))
        self.assertAlmostEqual(cut.faces()[new_face].area, original.faces()[edge_face].area)
        self.assertNotEqual(cut.faces()[new_face].center().X, original.faces()[edge_face].center().X)
        self.assertEqual(index(cut, ['body']).resolve(paint), {})

    def test_cylinder_and_cap_survive_tessellation_and_native_snapshot(self):
        part = cad.Cylinder(2.5, 8)
        before = index(part, ['base'])
        cylinder = next(i for i, face in enumerate(part.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        top = face_at(part, (0, 0, 1))
        paint = before.edit([], {cylinder, top}, BLUE)
        mesh = b123d_to_pro_mesh(part)
        self.assertGreater(mesh.n_cells, 20)
        self.assertEqual(index(part, ['base']).resolve(paint), {cylinder: BLUE, top: BLUE})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'appearance.fcad'
            save_snapshot(path, part, [], [], view={'face_appearances': paint})
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 76)
            restored, _, _, view = load_snapshot(path, include_view=True)
            self.assertAlmostEqual(restored.volume, part.volume, places=9)
            self.assertEqual(view['face_appearances'], paint)
            resolved = index(restored, ['base']).resolve(paint)
            self.assertEqual(set(resolved.values()), {BLUE})
            self.assertCountEqual([(restored.faces()[item].geom_type, round(restored.faces()[item].center().Z, 8))
                                   for item in resolved],
                                  [(part.faces()[item].geom_type, round(part.faces()[item].center().Z, 8))
                                   for item in (top, cylinder)])
            save_snapshot(path, part, [], [], view={'face_appearances': []})
            with zipfile.ZipFile(path) as archive:
                self.assertLess(json.loads(archive.read('manifest.json'))['version'], 76)

    def test_reject_curved_surfaces_without_supported_faces_and_unknown_owners(self):
        sphere = cad.Sphere(5) - cad.Pos(1, 0, 0) * cad.Cylinder(1, 12)
        wall = next(i for i, face in enumerate(sphere.faces()) if face.geom_type == cad.GeomType.SPHERE)
        for shape, names, face_id in ((sphere, ['base'], wall), (cad.Box(1, 1, 1), [None], 0)):
            with self.subTest(shape=type(shape).__name__):
                native = index(shape, names)
                self.assertIsNone(native.key(face_id))
                with self.assertRaisesRegex(ValueError, 'unambiguous'):
                    native.edit([], {face_id}, BLUE)
        shape = cad.Compound([cad.Box(3, 3, 3), cad.Pos(12, 0, 0) * cad.Box(3, 3, 3)])
        owners = BodyTopology.from_part(shape, list(shape.solids())).owners.copy()
        owners[0] = -1
        shared = FaceAppearanceIndex(shape, list(shape.solids()), ['a', 'b'], owners)
        self.assertIsNone(shared.key(0))
        self.assertIsNone(shared.key(len(owners)))

    def test_appearance_and_saved_reflection_overlay_coexist_without_mass_change(self):
        feature = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [4, 5, 6]})
        graph = FeatureGraph([feature])
        graph.rebuild()
        material = {'name': 'Steel', 'density_kg_m3': 7850.}
        graph = graph.edit_body_material([0], material)
        current = graph.latest_solid
        names = graph.body_names[feature.id]
        active = face_at(current, (0, 0, 1))
        paint = index(current, names).edit([], {active}, BLUE)
        overlay = SurfaceBook().add('environment', [names[0]], EnvironmentSettings()).serialize()
        before = combined_mass([MassInput(solid_integrals(current.solids()[0]), material['density_kg_m3'])])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'both.fcad'
            save_snapshot(path, current, [], [], feature_graph=graph,
                          view={'face_appearances': paint, 'surface_analyses': overlay})
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 76)
            _, _, _, reopened, view = load_snapshot(path, include_feature_graph=True, include_view=True)
            self.assertEqual(view['surface_analyses'], overlay)
            self.assertEqual(reopened.body_material(0), material)
            after = combined_mass([MassInput(solid_integrals(reopened.latest_solid.solids()[0]), reopened.body_material(0)['density_kg_m3'])])
            self.assertAlmostEqual(after.mass_kg, before.mass_kg)
            restored_face = face_at(reopened.latest_solid, (0, 0, 1))
            self.assertEqual(index(reopened.latest_solid, reopened.body_names[feature.id]).resolve(view['face_appearances']),
                             {restored_face: BLUE})
            save_snapshot(path, current, [], [], feature_graph=graph, view={'surface_analyses': overlay})
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 75)

    def test_invalid_appearance_data_is_rejected_at_file_boundary(self):
        entry = {'body': 'base', 'face': 'a' * 64, 'color': BLUE}
        for value in ({}, [entry, entry], [{**entry, 'face': 'A' * 64}],
                      [{**entry, 'color': '#abcd'}], [{**entry, 'body': ' '}],
                      [{**entry, 'index': 4}], [None], [entry] * 1025):
            with self.subTest(type=type(value).__name__):
                with self.assertRaises(ValueError):
                    validate_face_appearances(value)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'original.fcad'
            changed = Path(directory) / 'modified.fcad'
            save_snapshot(path, cad.Box(3, 3, 3), [], [], view={'face_appearances': [entry]})
            with zipfile.ZipFile(path) as archive:
                objects = {name: archive.read(name) for name in archive.namelist()}
            original = json.loads(objects['manifest.json'])
            for version, faces in ((75, [entry]), (76, []), (76, [entry, entry])):
                with self.subTest(version=version, faces=faces):
                    manifest = {**original, 'version': version, 'view': {'face_appearances': faces}}
                    with zipfile.ZipFile(changed, 'w') as archive:
                        for name, blob in objects.items():
                            archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else blob)
                    with self.assertRaisesRegex(ValueError, 'face appearance'):
                        load_snapshot(changed, include_view=True)
