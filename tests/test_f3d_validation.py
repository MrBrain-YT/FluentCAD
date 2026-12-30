"""Synthetic structural fixtures. No Fusion installation or model files required."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from UI.model.f3d_validation import validate_f3d


ASSET = 'FusionAssetName[Active]/'
DESIGN = ASSET + 'Design1/'
META = DESIGN + 'MetaStream.dat'
BULK = DESIGN + 'BulkStream.dat'
BREPS = ASSET + 'Breps.BlobParts/'
SOLID = 'BREP.12345678-0000-4000-8000-0123456789ab.smb'
STEP = b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;'


def counted(text, encoding='ascii'):
    return len(text).to_bytes(4, 'little') + text.encode(encoding)


def model(version='1-0'):
    name = counted('FusionAssetName', 'utf-16le')
    identity = counted('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee', 'utf-16le')
    return {
        'Manifest.dat': (counted(version) + counted('FusionDocType') + counted('.f3d', 'utf-16le')
                         + identity + b'\x01\0\0\0' + name),
        ASSET + 'Manifest.dat': name + identity + counted('FusionAssetType') + counted('Design'),
        META: counted('Design') + counted('Geometry'),
        BULK: counted('1') + counted('AssetSettings') + counted('ComponentsRoot') + counted(SOLID, 'utf-16le'),
        BREPS + SOLID: b'ASM BinaryFile4\0\r\x04body\0\x11\x0e\x03End\x0e\x02of\x0e\x03ASM\r\x04data',
    }


class F3DValidationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'Модель.f3d'

    def write(self, entries, compression=ZIP_DEFLATED):
        with ZipFile(self.path, 'w', compression=compression) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)

    def test_requires_no_preview_properties_or_history_and_leaves_file_untouched(self):
        self.write(model())
        before = self.path.read_bytes()
        self.assertIsNone(validate_f3d(self.path))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_version_design_number_and_record_at_chunk_boundary(self):
        entries = model('19-7-123-1234')
        reference = counted(SOLID, 'utf-16le')
        entries[BULK] = entries[BULK].removesuffix(reference).ljust(1024 * 1024 - 20, b'\0') + reference
        self.write({name.replace('Design1/', 'Design27/'): value for name, value in entries.items()}, ZIP_STORED)
        self.assertIsNone(validate_f3d(str(self.path)))

    def test_long_segment_type_must_match_manifest_and_metadata(self):
        long_name = 'FusionDesignSegmentType'
        entries = {name.replace('Design1/', long_name + '1/'): data
                   for name, data in model().items()}
        key = ASSET + 'Manifest.dat'
        entries[key] = entries[key].replace(counted('Design'), counted(long_name))
        self.write(entries)
        with self.assertRaises(ValueError):
            validate_f3d(self.path)
        entries[ASSET + long_name + '1/MetaStream.dat'] = counted(long_name) + counted('Geometry')
        self.write(entries)
        validate_f3d(self.path)

    def test_missing_empty_step_or_truncated_archive(self):
        with self.assertRaises(ValueError):
            validate_f3d(self.path)
        self.write(model())
        data = self.path.read_bytes()
        for content in (b'', STEP, data[:-22], STEP + data):
            with self.subTest(prefix=content[:10], length=len(content)):
                self.path.write_bytes(content)
                with self.assertRaises(ValueError):
                    validate_f3d(self.path)

    def test_zip_of_step_or_similarly_named_placeholders_is_insufficient(self):
        for entries in ({}, {'Manifest.dat': b'FusionDocType', 'part.step': STEP},
                        {name: b'placeholder' for name in model()}):
            with self.subTest(names=tuple(entries)):
                self.write(entries)
                with self.assertRaises(ValueError):
                    validate_f3d(self.path)

    def test_each_required_entry_must_exist_and_carry_model_data(self):
        for name in model():
            for replacement in (None, b'', STEP):
                with self.subTest(name=name, replacement=replacement):
                    entries = model()
                    if replacement is None:
                        del entries[name]
                    else:
                        entries[name] = replacement
                    self.write(entries)
                    with self.assertRaises(ValueError):
                        validate_f3d(self.path)

    def test_mismatched_asset_stream_or_geometry_is_rejected(self):
        entries = model()
        other = SOLID.replace('12345678-', '11111111-')
        wrong_type = entries['Manifest.dat'].replace(counted('.f3d', 'utf-16le'), counted('.f3z', 'utf-16le'))
        for name, data in (
            ('Manifest.dat', entries['Manifest.dat'].replace(b'a\0a\0', b'b\0b\0')),
            ('Manifest.dat', wrong_type),
            (META, counted('Design')),
            (BULK, STEP + entries[BULK]),
            (BULK, entries[BULK] + counted(other, 'utf-16le')),
            (BULK, counted('1') + counted('ComponentsRoot') + counted(SOLID + 'h', 'utf-16le')),
            (BREPS + SOLID, entries[BREPS + SOLID][:-1]),
            (BREPS + SOLID, entries[BREPS + SOLID].replace(b'body', b'junk')),
        ):
            with self.subTest(name=name, data=data):
                self.write({**entries, name: data})
                with self.assertRaises(ValueError):
                    validate_f3d(self.path)

    def test_streams_must_belong_to_same_design(self):
        entries = model()
        entries[BULK.replace('Design1/', 'Design2/')] = entries.pop(BULK)
        self.write(entries)
        with self.assertRaises(ValueError):
            validate_f3d(self.path)

    def test_multiple_solid_references_and_optional_entries(self):
        entries = model()
        other = SOLID.replace('12345678-', '11111111-')
        entries[BULK] += counted(other, 'utf-16le') + counted(SOLID, 'utf-16le')
        entries[BREPS + other] = entries[BREPS + SOLID]
        entries[ASSET + 'Previews/'] = b''
        entries['Properties.dat'] = b''
        self.write(entries)
        self.assertIsNone(validate_f3d(self.path))

    def test_duplicate_entry_is_ambiguous(self):
        self.write(model())
        with ZipFile(self.path, 'a') as archive, self.assertWarns(UserWarning):
            archive.writestr(BULK, model()[BULK])
        with self.assertRaises(ValueError):
            validate_f3d(self.path)

    def test_crc_checked_even_for_optional_entries(self):
        self.write({**model(), 'Properties.dat': b'optional-data'}, ZIP_STORED)
        self.path.write_bytes(self.path.read_bytes().replace(b'optional-data', b'optional-DATA'))
        with self.assertRaises(ValueError):
            validate_f3d(self.path)

    def test_inconsistent_uncompressed_size_is_rejected(self):
        self.write(model())
        data = bytearray(self.path.read_bytes())
        start = data.index(b'PK\x01\x02') + 24
        data[start:start + 4] = (len(model()['Manifest.dat']) + 1).to_bytes(4, 'little')
        self.path.write_bytes(data)
        with self.assertRaises(ValueError):
            validate_f3d(self.path)

    def test_bad_deflate_stream_raises_value_error(self):
        self.write(model())
        data = bytearray(self.path.read_bytes())
        # Skip the first local header, name and extra fields. Deflate block type 3 is reserved.
        start = 30 + int.from_bytes(data[26:28], 'little') + int.from_bytes(data[28:30], 'little')
        data[start] |= 0b110
        self.path.write_bytes(data)
        with self.assertRaises(ValueError):
            validate_f3d(self.path)
