"""Exact native solid review for the authored shared Form Box slot only."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Solid

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_box import FORM_BOX_KIND, native_form_box_volume
from UI.model.form_box_solid_output import _native_record, _unique_shapes, reviewed_form_box_solid
from UI.model.form_shared_box import build_shared_form_box, shared_box_arguments, transform_shared_box_cage
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot


def scene():
    stock = Feature.create('Исходное тело', 'frozen_body', {'brep': encode_body(cad.Box(3, 5, 6))})
    args = shared_box_arguments(origin=(7., 8., 9.), size=(10., 20., 30.), spans=(2, 3, 1))
    args = transform_shared_box_cage(args, 5, 0, 0, 'vertex', translation=(.1, .2, .3),
                                     rotation_axis='z', degrees=0., factor=1.)
    form = Feature.create('Замкнутая форма', FORM_BOX_KIND, args, stock.id)
    return FeatureGraph([stock, form]), stock, form


class FormBoxSolidOutputTest(TestCase):
    def assert_copy(self, graph, form):
        names = graph.body_names[form.id]
        source = graph.results[form.id].solids()[names.index(f'body:{form.id}')]
        result = reviewed_form_box_solid(graph, form.id, f'body:{form.id}')
        self.assertEqual(_native_record(result), _native_record(source))
        self.assertAlmostEqual(native_form_box_volume(result), native_form_box_volume(source), places=8)
        self.assertGreater((result.center() - cad.Vector(0, 0, 0)).length, 10.)
        self.assertEqual((len(result.shells()), len(result.faces()), len(result.edges()), len(result.vertices())),
                         (1, 6, 12, 8))
        old = _unique_shapes(source.wrapped)
        self.assertTrue(all(not shape.IsPartner(member) for shape in _unique_shapes(result.wrapped) for member in old))
        return result

    def test_exact_closed_solid_does_not_change_authored_form_or_previous_stock(self):
        graph, _, form = scene()
        before = graph.to_data()
        self.assert_copy(graph, form)
        self.assertEqual(graph.blocked, {})
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(len(graph.results[form.id].solids()), 2)

    def test_same_geometry_with_new_native_owner_after_reopen(self):
        graph, _, form = scene()
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Форма.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
        one = self.assert_copy(graph, form)
        other = self.assert_copy(opened, form)
        self.assertEqual(_native_record(one), _native_record(other))
        self.assertFalse(one.wrapped.IsPartner(other.wrapped))

    def test_earlier_stock_and_non_form_are_not_conversion_candidates(self):
        graph, stock, form = scene()
        with self.assertRaisesRegex(ValueError, 'earlier stock'):
            reviewed_form_box_solid(graph, form.id, graph.body_names[stock.id][0])
        with self.assertRaisesRegex(ValueError, 'shared-cage Form Box'):
            reviewed_form_box_solid(graph, stock.id, graph.body_names[stock.id][0])

    def test_unrelated_valid_spline_solid_in_authored_slot_is_rejected(self):
        graph, _, form = scene()
        stock, source = graph.results[form.id].solids()
        replacement = build_shared_form_box(shared_box_arguments(origin=(8., 8., 9.), size=(10., 20., 30.)))
        self.assertEqual(len(source.edges()), len(replacement.edges()))
        graph.results[form.id] = cad.Part([stock, replacement])
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            reviewed_form_box_solid(graph, form.id, f'body:{form.id}')

    def test_copy_cannot_share_even_one_native_owner_with_editable_form(self):
        graph, _, form = scene()

        source = graph.results[form.id].solids()[-1]
        native = TopoDS_Solid()
        builder = BRep_Builder()
        builder.MakeSolid(native)
        builder.Add(native, source.shells()[0].wrapped)
        native.Orientation(source.wrapped.Orientation())
        alias = cad.Solid(native)
        self.assertFalse(alias.wrapped.IsPartner(source.wrapped))
        self.assertTrue(alias.shells()[0].wrapped.IsPartner(source.shells()[0].wrapped))
        self.assertTrue(alias.is_valid)
        with patch('UI.model.form_box_solid_output._restore_native_record', return_value=alias):
            with self.assertRaisesRegex(ValueError, 'would change'):
                reviewed_form_box_solid(graph, form.id, f'body:{form.id}')
