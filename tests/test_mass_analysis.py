"""Center of Mass exact CAD properties and conservative document references."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import build123d as cad
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.document_view import validate_document_view
from UI.model.mass_analysis import MassAnalysis, MassBook, MassCache, MassTarget
from UI.model.mass_properties import MassInput, combined_mass, solid_integrals


def box(x=0, size=(2, 4, 6)):
    return cad.Box(*size).moved(cad.Pos(x, 0, 0)).solids()[0]


class MassGeometryTest(unittest.TestCase):
    def test_exact_translated_box_and_rotated_central_inertia(self):
        solid = box(10000)
        data = solid_integrals(solid)
        self.assertAlmostEqual(data.volume_mm3, 48)
        np.testing.assert_allclose(data.center_mm, (10000, 0, 0), atol=1e-10)
        np.testing.assert_allclose(data.inertia_mm5, np.diag((208, 160, 80)), atol=1e-8)
        turned = solid_integrals(solid.rotate(cad.Axis.Z, 90))
        np.testing.assert_allclose(turned.center_mm, (0, 10000, 0), atol=1e-10)
        np.testing.assert_allclose(turned.inertia_mm5, np.diag((160, 208, 80)), atol=1e-8)

    def test_hole_offsets_center_and_reduces_volume(self):
        cube = cad.Box(10, 10, 10)
        hole = cad.Cylinder(2, 10).moved(cad.Pos(2, 0, 0))
        data = solid_integrals((cube - hole).solids()[0])
        removed = np.pi * 40
        self.assertAlmostEqual(data.volume_mm3, 1000 - removed, places=7)
        np.testing.assert_allclose(data.center_mm, (-2 * removed / (1000 - removed), 0, 0), atol=1e-8)

    def test_combines_with_parallel_axis_and_density(self):
        one, two = solid_integrals(box(0)), solid_integrals(box(10))
        result = combined_mass([MassInput(one), MassInput(two)])
        self.assertIsNone(result.mass_kg)
        self.assertEqual(result.inertia_units, 'mm⁵')
        np.testing.assert_allclose(result.center_mm, (5, 0, 0), atol=1e-10)
        np.testing.assert_allclose(result.inertia, np.diag((416, 2720, 2560)), atol=1e-8)
        weighted = combined_mass([MassInput(one, 1000), MassInput(two, 3000)])
        self.assertEqual(weighted.inertia_units, 'kg·mm²')
        self.assertAlmostEqual(weighted.mass_kg, .000192)
        np.testing.assert_allclose(weighted.center_mm, (7.5, 0, 0), atol=1e-10)
        np.testing.assert_allclose(weighted.inertia, np.diag((.000832, .00424, .00392)), atol=1e-10)

    def test_volume_is_weight_not_body_count(self):
        a, b = solid_integrals(box()), solid_integrals(box(6, (4, 4, 6)))
        result = combined_mass([MassInput(a), MassInput(b)])
        self.assertAlmostEqual(result.volume_mm3, 144)
        self.assertAlmostEqual(result.center_mm[0], 4)

    def test_non_solid_and_invalid_or_mixed_density(self):
        with self.assertRaises(ValueError):
            solid_integrals(cad.Vertex(0, 0, 0))
        with self.assertRaises(ValueError):
            solid_integrals(cad.Compound([box(), box(10)]))
        data = solid_integrals(box())
        for value in (0, -1, True, float('nan'), float('inf'), '1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MassInput(data, value)
        with self.assertRaises(ValueError):
            combined_mass([MassInput(data), MassInput(data, 12)])
        with self.assertRaises(ValueError):
            combined_mass([])


class SavedMassAnalysisTest(unittest.TestCase):
    def test_rebuild_uses_lineage_and_refreshes_center_without_reordering_targets(self):
        first, second = box(), box(15)
        entry = MassAnalysis('abc', 'Center', (MassTarget.from_body((first, second), ('a', 'b'), 0, 1000),))
        cache = MassCache()
        self.assertAlmostEqual(cache.evaluate(entry, (first, second), ('a', 'b')).center_mm[0], 0)
        changed = box(28, (4, 4, 6))
        cache.transition([second, changed])
        result = cache.evaluate(entry, (second, changed), ('b', 'a'))
        self.assertAlmostEqual(result.center_mm[0], 28)
        self.assertAlmostEqual(result.mass_kg, .000096)
        for names in (('b', None), ('a', 'a')):
            with self.subTest(names=names), self.assertRaises(ValueError):
                cache.evaluate(entry, (second, changed), names)

    def test_legacy_rejects_missing_and_ambiguous_signature(self):
        saved = box()
        target = MassTarget.from_body((saved, box(10)), (None, None), 0)
        self.assertIsInstance(target.reference, dict)
        self.assertEqual(target.resolve((box(10), saved), (None, None)), 1)
        with self.assertRaises(ValueError):
            target.resolve((box(99), box(10)), (None, None))
        with self.assertRaises(ValueError):
            target.resolve((saved, box()), (None, None))

    def test_cache_integrates_once_across_analyses_and_retains_unchanged_solids(self):
        one, two = box(), box(10)
        a = MassAnalysis('a', 'Center 1', (MassTarget('a'), MassTarget('b')))
        b = MassAnalysis('b', 'Center 2', (MassTarget('a', 1000),))
        cache = MassCache()
        with patch('UI.model.mass_analysis.solid_integrals', wraps=solid_integrals) as compute:
            cache.evaluate(a, (one, two), ('a', 'b'))
            cache.evaluate(b, (one, two), ('a', 'b'))
            self.assertEqual(compute.call_count, 2)
            reconstructed_wrappers = tuple(cad.Solid(body.wrapped) for body in (one, two))
            cache.transition(reconstructed_wrappers)
            cache.evaluate(a, reconstructed_wrappers, ('a', 'b'))
            self.assertEqual(compute.call_count, 2)
            moved = one.moved(cad.Pos(20, 0, 0))
            cache.transition([moved, two])
            cache.evaluate(a, (moved, two), ('a', 'b'))
            self.assertEqual(compute.call_count, 3)

    def test_document_view_round_trip_and_invalid_ids_names_densities(self):
        book = MassBook().add((MassTarget('a', 10), MassTarget('b', 20)))
        key = book.entries[0].identity
        updated = book.edit(key, name='Center of assembly', visible=False)
        settings = validate_document_view({'mass_analyses': updated.serialize()})
        self.assertEqual(MassBook.load(settings['mass_analyses']), updated)
        self.assertEqual(MassBook.load(None), MassBook())
        self.assertEqual(updated.remove(key).entries, ())
        for invalid in (
            updated.serialize() * 2, [{'id': key}], [{'id': key, 'name': 'n', 'visible': 1, 'targets': []}],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_document_view({'mass_analyses': invalid})
        with self.assertRaises(ValueError):
            MassBook().add((MassTarget('a', 10), MassTarget('b')))
