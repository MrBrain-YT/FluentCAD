"""Verify the archive-only display path even without a native CADIR decoder."""
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from test_f3d_timeline import _KINDS, _NAMES, _model, _ref, _refs, _streams, _text
from test_f3z_import import archive
from UI.model import f3d_timeline as timeline, fusion_documents as documents


def binary_archive(primary, extra):
    streams = {key: bytes(value) for key, value in _streams(primary, extra).items()}
    return archive({'Manifest.dat': b'fixture', 'FusionAssetName[Active]/Manifest.dat': b'fixture', **streams})


class SourceHistoryTest(TestCase):
    def setUp(self):
        self.enterContext(patch.object(documents, '_read_graph', side_effect=ValueError('unsupported CADIR')))
        self.geometry = self.enterContext(patch.object(documents, '_geometry', return_value=('solid',)))

    def decode(self, raw):
        snapshot, frozen, history = documents.decode_snapshot(raw, '.f3d', Event(), include_source_history=True)
        self.assertTrue(frozen)
        self.assertEqual(snapshot, ('solid',))
        return history

    def test_verified_names_types_and_native_order_survive_missing_cadir(self):
        data = binary_archive(*_model())
        group, = self.decode(data)
        self.assertEqual([s.name for s in group.steps], _NAMES)
        self.assertEqual([s.kind for s in group.steps], _KINDS)
        self.assertEqual(documents.decode_snapshot(data, '.f3d', Event()), (('solid',), True))
        assembly = documents.AssemblyParts(documents.CloudFile('p', 'f', 's', 'A', None, object()),
                                           (('Component.f3d', data),))
        opened = documents.open_member(assembly, 0, Event())
        self.assertEqual(opened.source_history, (group,))
        self.assertTrue(opened.geometry_only)

    def test_unsupported_or_contradictory_record_never_exposes_partial_steps(self):
        for ids in ([10, 11, 12], [10, 11, 13, 12], [10, 11, 12, 12]):
            primary, extra = _model()
            primary[5] = timeline._TIMELINE, bytes(6) + _ref(3) + _refs(ids)
            with self.subTest(ids=ids):
                self.assertEqual(self.decode(binary_archive(primary, extra)), ())
        primary, extra = _model()
        primary[13] = timeline._BASE, primary[13][1]
        self.assertEqual(self.decode(binary_archive(primary, extra)), ())
        for name in ('\u202ePad', 'A\x00B', 'X' * 257):
            primary, extra = _model()
            guid, data = primary[12]
            primary[12] = guid, data.replace(_text(_NAMES[2], True), _text(name, True))
            self.assertEqual(self.decode(binary_archive(primary, extra)), ())

    def test_step_is_never_a_history_source_and_invalid_zip_never_reaches_geometry(self):
        with self.assertRaises(documents.FusionError):
            self.decode(b'not an archive')
        self.geometry.assert_not_called()
        with patch.object(documents, 'source_steps', side_effect=AssertionError('unexpected F3D decode')):
            result = documents.decode_snapshot(b'ISO-10303-21; Sketch1 Extrude1', '.step', Event(),
                                               include_source_history=True)
        self.assertEqual(result, (('solid',), False, ()))
