"""Portable native package revision and no-overwrite contracts."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from UI.model.derive_solid import prepare_derive_insert, read_derive_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.portable_project import (
    PACKAGE_FORMAT, export_package, review_export, review_import, unpack_package, validate_pin,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def save_box(path, size=6.):
    step = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [size, 10., 12.]})
    graph = FeatureGraph([step])
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
    return graph


def linked_project(folder):
    source = folder / 'source.fcad'
    save_box(source)
    model = read_derive_source(source)
    graph, feature_id = prepare_derive_insert(FeatureGraph(), model, [model.bodies[0].identity])
    project = folder / 'assembly.fcad'
    save_snapshot(project, graph.latest_solid, [], [], feature_graph=graph)
    return project, source, feature_id


class ProjectPackageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def test_roundtrip_preserves_native_history_and_explicit_exact_link_bytes(self):
        project, source, feature_id = linked_project(self.root)
        export = review_export(project)
        pin, = export.pins
        self.assertEqual((pin.name, pin.digest), (source.name, sha256(source.read_bytes()).hexdigest()))
        target = self.root / 'archive.fcadpack'
        written = export_package(export, {pin: (source, validate_pin(source, pin))}, target)
        self.assertEqual(written, target)
        extraction = review_import(target)
        destination = unpack_package(extraction, self.root)
        self.assertNotEqual(destination, project)
        self.assertEqual(destination.read_bytes(), project.read_bytes())
        self.assertEqual((destination.parent / 'Sources' / pin.digest / source.name).read_bytes(),
                         source.read_bytes())
        *_, graph = load_snapshot(destination, include_feature_graph=True)
        self.assertEqual(graph.latest_solid_id, feature_id)
        moved = unpack_package(extraction, self.root)
        self.assertNotEqual(moved, destination)

    def test_export_never_uses_an_external_name_or_overwrites_existing_target(self):
        project, source, _ = linked_project(self.root)
        export = review_export(project)
        pin, = export.pins
        target = self.root / 'existing.fcadpack'
        target.write_bytes(b'keep original')
        with self.assertRaisesRegex(ValueError, 'explicitly selected'):
            export_package(export, {}, target)
        with self.assertRaises(FileExistsError):
            export_package(export, {pin: (source, validate_pin(source, pin))}, target)
        self.assertEqual(target.read_bytes(), b'keep original')
        self.assertFalse(any(path.name.startswith('.fcad-package-') for path in self.root.iterdir()))

    def test_source_revision_change_and_document_switch_refuse_export(self):
        project, source, _ = linked_project(self.root)
        export = review_export(project)
        pin, = export.pins
        stamp = validate_pin(source, pin)
        target = self.root / 'no.fcadpack'
        with self.assertRaisesRegex(ValueError, 'changed'):
            export_package(export, {pin: (source, stamp)}, target, current=lambda: False)
        save_box(source, 9.)
        with self.assertRaisesRegex(ValueError, 'pinned revision'):
            validate_pin(source, pin)
        with self.assertRaises(ValueError):
            export_package(export, {pin: (source, stamp)}, target)
        self.assertFalse(target.exists())

    def test_discard_new_extraction_if_document_becomes_stale_during_write(self):
        project = self.root / 'part.fcad'
        save_box(project)
        review = review_export(project)
        package = export_package(review, {}, self.root / 'part.fcadpack')
        preview = review_import(package)

        def still_current():
            return not any(self.root.glob('FluentCAD-*/part.fcad'))

        with self.assertRaisesRegex(ValueError, 'target folder changed'):
            unpack_package(preview, self.root, still_current)
        self.assertFalse(any(self.root.glob('FluentCAD-*')))
        self.assertTrue(project.is_file())
        self.assertTrue(package.is_file())

    def test_import_refuses_extra_entries_and_tampered_content_without_extraction(self):
        project = self.root / 'part.fcad'
        save_box(project)
        package = self.root / 'part.fcadpack'
        data = project.read_bytes()
        manifest = {'format': PACKAGE_FORMAT, 'version': 1,
                    'project': {'name': project.name, 'digest': sha256(data).hexdigest()}, 'sources': []}
        with ZipFile(package, 'w') as archive:
            archive.writestr('manifest.json', json.dumps(manifest))
            archive.writestr(f'project/{project.name}', data)
            archive.writestr('unlisted.txt', b'not part of the project')
        with self.assertRaisesRegex(ValueError, 'outside its manifest'):
            review_import(package)
        with ZipFile(package, 'w') as archive:
            archive.writestr('manifest.json', json.dumps(manifest))
            archive.writestr(f'project/{project.name}', data[:-1] + bytes([data[-1] ^ 1]))
        preview = review_import(package)
        with self.assertRaisesRegex(ValueError, 'digest'):
            unpack_package(preview, self.root)
        self.assertFalse(any(path.name.startswith('FluentCAD-') for path in self.root.iterdir()))
