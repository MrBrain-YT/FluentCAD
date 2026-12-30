"""Model evidence for independent local rows and column in one exact Form surface."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FormPlaneProjectionError, bake_form_refinement, form_chart,
    insert_local_column_knot, insert_local_knot, set_local_form_column_pole,
)
from UI.model.form_plane_local_lattice import (
    FORM_PLANE_LOCAL_LATTICE, FORM_PLANE_LOCAL_LATTICE_ARCHIVE,
    insert_form_local_lattice, move_form_lattice_poles, authored_lattice_controls,
    form_lattice_displacement, reduce_form_lattice_movement,
)
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_form_plane_local_column import sample, surface


def lattice_base():
    return {'origin': [2., 3., -1.], 'span': [20., 15.], 'spans': [2, 3],
            'heights': [.18 * ((i * 3 + j * 2) % 4) for j in range(6) for i in range(5)]}


def lattice():
    return insert_form_local_lattice(lattice_base(), rows=((0, .31), (5, .76)), column=0, v_at=.52)


def moved_lattice():
    return move_form_lattice_poles(lattice(), [
        ('first_row', 2, [.05, -.03, .22]),
        ('second_row', 3, [.02, .03, -.29]),
        ('column', 3, [-.04, .04, .32]),
    ])


class FormPlaneLocalLatticeTest(TestCase):
    def assert_point(self, first, second):
        self.assertLess((first - second).length, 2.e-8)

    def test_exact_zero_offset_insertion_does_not_change_source_face_or_coarse_cage(self):
        base = lattice_base()
        original = deepcopy(base)
        inserted = insert_form_local_lattice(base, rows=((0, .31), (5, .76)), column=0, v_at=.52)
        frame = cad.Plane(origin=(5., 6., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        a, b = surface(base, frame), surface(inserted, frame)
        for u in (0., .12, .31, .55, .76, .9, 1.):
            for v in (0., .14, .37, .52, .78, 1.):
                self.assert_point(sample(a, u, v), sample(b, u, v))
        chart = form_chart(inserted)
        self.assertEqual(form_chart(base).control_rows, chart.control_rows)
        self.assertEqual([field.support for field in chart.local_lattice.rows], [(0., 1./3.), (2./3., 1.)])
        self.assertEqual(chart.local_lattice.column.support, (0., .5))
        self.assertEqual((chart.u_knots.count(.31), chart.u_knots.count(.76), chart.v_knots.count(.52)), (1, 1, 1))
        self.assertEqual(base, original)

    def test_three_fields_superpose_and_respect_each_original_local_support(self):
        base = lattice_base()
        moved = moved_lattice()
        forms = []
        for source, station, pole, delta in ((0, .31, 2, (.05, -.03, .22)), (5, .76, 3, (.02, .03, -.29))):
            row = insert_local_knot(base, source, station)
            row['local_row']['offsets'][pole] = delta[2]
            row['local_row']['offsets_uv'] = [[0., 0.] for _ in row['local_row']['offsets']]
            row['local_row']['offsets_uv'][pole] = list(delta[:2])
            forms.append(row)
        forms.append(set_local_form_column_pole(insert_local_column_knot(base, 0, .52), 3, [-.04, .04, .32]))
        old, combo, a, b, c, baked = (surface(args) for args in (base, moved, *forms, bake_form_refinement(moved)))
        for u, v in ((.1, .12), (.24, .24), (.31, .29), (.67, .18), (.23, .79), (.74, .83)):
            p = sample(old, u, v)
            self.assert_point(sample(combo, u, v), sample(a, u, v) + sample(b, u, v) + sample(c, u, v) - p * 2.)
            self.assert_point(sample(baked, u, v), sample(combo, u, v))
        for u, v in ((.71, .61), (.77, .44)):
            self.assert_point(sample(combo, u, v), sample(old, u, v))
        self.assertGreater((sample(combo, .26, .17) - sample(old, .26, .17)).length, 1.e-3)
        self.assertGreater((sample(combo, .61, .86) - sample(old, .61, .86)).length, 1.e-3)
        self.assertLess(form_chart(moved).projection_bound, 1.)

    def test_authored_display_sequences_match_the_three_independent_cages(self):
        base = lattice_base()
        coarse, sequences = authored_lattice_controls(moved_lattice())
        self.assertEqual(coarse, form_chart(base).control_rows)
        independent = []
        for index, station, pole, delta in (
            (0, .31, 2, (.05, -.03, .22)), (5, .76, 3, (.02, .03, -.29)),
        ):
            row = insert_local_knot(base, index, station)
            row['local_row']['offsets'][pole] = delta[2]
            row['local_row']['offsets_uv'] = [[0., 0.] for _ in row['local_row']['offsets']]
            row['local_row']['offsets_uv'][pole] = list(delta[:2])
            independent.append(form_chart(row).control_rows[index])
        column = set_local_form_column_pole(insert_local_column_knot(base, 0, .52), 3, [-.04, .04, .32])
        independent.append(form_chart(column).local_column.poles)
        self.assertEqual([name for name, _ in sequences], ['first_row', 'second_row', 'column'])
        self.assertEqual(tuple(points for _, points in sequences), tuple(independent))
        self.assertEqual(tuple(len(points) for _, points in sequences), (6, 6, 7))

    def test_ambiguous_stations_conflicting_modes_and_unsafe_joint_move_refuse(self):
        for rows, regex in (
            (((0, .31), (0, .76)), 'different U rows'),
            (((5, .76), (0, .31)), 'original cage order'),
            (((0, .31), (5, .31)), 'Separate both U insertions'),
            (((0, .50), (5, .76)), 'separated internal'),
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, regex):
                insert_form_local_lattice(lattice_base(), rows=rows, column=0, v_at=.52)
        inserted = lattice()
        before = deepcopy(inserted)
        with self.assertRaisesRegex(ValueError, 'unrefined Form Plane'):
            insert_form_local_lattice(inserted, rows=((0, .31), (5, .76)), column=0, v_at=.52)
        with self.assertRaises(FormPlaneProjectionError):
            move_form_lattice_poles(inserted, [('first_row', 2, [35., 0., 0.]),
                                               ('column', 3, [0., -40., 0.])])
        with self.assertRaisesRegex(ValueError, 'distinct pole'):
            move_form_lattice_poles(inserted, [('first_row', 2, [0., 0., 1.])] * 2)
        self.assertEqual(inserted, before)

    def test_joint_reduction_keeps_each_original_vector_and_yields_a_native_face(self):
        source = moved_lattice()
        original = deepcopy(source)
        movements = [('first_row', 2, [35., 0., 1.]), ('second_row', 3, [-20., 12., -2.]),
                     ('column', 3, [0., -40., .5])]
        frame = cad.Plane(origin=(5., 6., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        with self.assertRaises(FormPlaneProjectionError):
            move_form_lattice_poles(source, movements)
        reduced = reduce_form_lattice_movement(source, movements, plane=frame)
        self.assertGreater(reduced.fraction, .01)
        self.assertLess(reduced.fraction, .99)
        expected = deepcopy(source)
        spec = expected[FORM_PLANE_LOCAL_LATTICE]
        for record, (_, pole, vector) in zip((*spec['rows'], spec['column']), movements, strict=True):
            offsets = record['offsets_xyz']
            offsets[pole] = [value + reduced.fraction * delta
                             for value, delta in zip(offsets[pole], vector, strict=True)]
        self.assertEqual(reduced.proposal, expected)
        self.assertEqual(source, original)
        self.assertLessEqual(form_chart(reduced.proposal).projection_bound, .83)
        self.assertTrue(reduced.surface.face.is_valid)
        exact = surface(reduced.proposal, frame)
        for u, v in ((.21, .22), (.4, .57), (.84, .93)):
            self.assert_point(reduced.surface.face.position_at(u, v), sample(exact, u, v))
        self.assertGreater((sample(exact, .21, .22) - sample(surface(source, frame), .21, .22)).length, .001)

    def test_trials_are_isolated_and_decline_unnecessary_or_invalid_reduction(self):
        source = moved_lattice()
        original = deepcopy(source)
        vector = [.1, -.02, .04]
        movements = [('column', 3, vector)]
        _, draft = form_lattice_displacement(source, movements)
        self.assertEqual(draft(0.), original)
        self.assertEqual(draft(1.), move_form_lattice_poles(source, movements))
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_form_lattice_movement(source, movements)
        with self.assertRaisesRegex(ValueError, 'at least one lattice pole'):
            reduce_form_lattice_movement(source, [('column', 3, [0., 0., 0.])])
        for bad in (-.01, 1.01, float('nan'), float('inf'), True, '0.5'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'fraction'):
                draft(bad)
        before = draft(.5)
        vector[0] = 100.
        source[FORM_PLANE_LOCAL_LATTICE]['column']['offsets_xyz'][3][0] = -9.
        returned = draft(.5)
        returned['span'][0] = -1.
        self.assertEqual(draft(.5), before)
        self.assertEqual(draft(0.), original)

    def test_archive_roundtrip_and_ordinary_surface_keep_the_proven_lattice_shape(self):
        plane = Feature.create('Плоскость с локальной решёткой', FORM_PLANE_KIND, moved_lattice())
        output = Feature.create('Обычная поверхность', FORM_PLANE_OUTPUT_KIND, {}, plane.id)
        graph = FeatureGraph([plane, output])
        with TemporaryDirectory() as work:
            fresh, old = (Path(work, name) for name in ('lattice.fcad', 'older.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], FORM_PLANE_LOCAL_LATTICE_ARCHIVE)
            rewrite_manifest(fresh, old, lambda m: m.update(version=870))
            with self.assertRaisesRegex(ValueError, 'Unsupported Form archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assertEqual(loaded.feature_step(plane.id).parameters[FORM_PLANE_LOCAL_LATTICE],
                         plane.parameters[FORM_PLANE_LOCAL_LATTICE])
        first, second = (loaded.results[item.id].face for item in (plane, output))
        self.assertFalse(first.wrapped.IsPartner(second.wrapped))
        for u, v in ((.21, .22), (.4, .57), (.84, .93)):
            self.assert_point(first.position_at(u, v), second.position_at(u, v))

    def test_four_local_fields_are_exactly_additive_and_leave_the_coarse_cage(self):
        base = lattice_base()
        four = insert_form_local_lattice(base, rows=((0, .31), (5, .76)), column=0, v_at=.52,
                                         second_column=(4, .81))
        p, q = surface(base), surface(four)
        for u in (0., .2, .31, .76, .93, 1.):
            for v in (0., .21, .52, .81, .93, 1.):
                self.assert_point(sample(p, u, v), sample(q, u, v))
        moved = move_form_lattice_poles(four, [('first_row', 2, [.05, -.03, .22]),
                                               ('second_row', 3, [.02, .03, -.29]),
                                               ('column', 3, [-.04, .04, .32]),
                                               ('second_column', 4, [.02, -.03, -.18])])
        single = set_local_form_column_pole(insert_local_column_knot(base, 4, .81), 4, [.02, -.03, -.18])
        first_three, last, combined = (surface(args) for args in (moved_lattice(), single, moved))
        for u, v in ((.1, .12), (.24, .24), (.31, .29), (.67, .18), (.23, .79), (.74, .83)):
            self.assert_point(sample(combined, u, v), sample(first_three, u, v) + sample(last, u, v) - sample(p, u, v))
        coarse, sequences = authored_lattice_controls(moved)
        self.assertEqual(coarse, form_chart(base).control_rows)
        self.assertEqual(tuple(name for name, _ in sequences), ('first_row', 'second_row', 'column', 'second_column'))
        self.assertEqual(sequences[-1][1], form_chart(single).local_column.poles)
        self.assertEqual(form_chart(moved).v_knots.count(.81), 1)
        self.assertLess(form_chart(moved).projection_bound, 1.)
        with self.assertRaises(FormPlaneProjectionError):
            move_form_lattice_poles(four, [('second_column', 4, [-40., 0., 0.])])
        for record in ((0, .81), (4, .52)):
            with self.assertRaises(ValueError):
                insert_form_local_lattice(base, rows=((0, .31), (5, .76)), column=0, v_at=.52,
                                          second_column=record)

    def test_four_field_archive_is_versioned_and_reopens_as_independently_editable(self):
        from UI.model.form_plane_local_lattice import FORM_PLANE_DOUBLE_COLUMN_ARCHIVE

        four = insert_form_local_lattice(lattice_base(), rows=((0, .31), (5, .76)), column=0, v_at=.52,
                                         second_column=(4, .81))
        recipe = move_form_lattice_poles(four, [('second_column', 4, [.02, -.03, -.18])])
        original = deepcopy(recipe)
        step = Feature.create('Четыре локальных поля', FORM_PLANE_KIND, recipe)
        output = Feature.create('Обычная поверхность', FORM_PLANE_OUTPUT_KIND, {}, step.id)
        graph = FeatureGraph([step, output])
        with TemporaryDirectory() as work:
            fresh, old = (Path(work, name) for name in ('lattice4.fcad', 'older.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], FORM_PLANE_DOUBLE_COLUMN_ARCHIVE)
            rewrite_manifest(fresh, old, lambda m: m.update(version=FORM_PLANE_LOCAL_LATTICE_ARCHIVE))
            with self.assertRaisesRegex(ValueError, 'Unsupported Form archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        args = loaded.feature_step(step.id).parameters
        changed = move_form_lattice_poles(args, [('second_column', 4, [.01, .01, .06])])
        self.assertEqual(args, original)
        self.assertNotEqual(changed, original)
        first, second = (loaded.results[item.id].face for item in (step, output))
        self.assertFalse(first.wrapped.IsPartner(second.wrapped))
        for u, v in ((.21, .22), (.4, .57), (.84, .93)):
            self.assert_point(first.position_at(u, v), second.position_at(u, v))

    def test_existing_moved_lattice_can_gain_a_second_column_without_moving_any_surface_point(self):
        from UI.model.form_plane_local_lattice import extend_form_local_lattice, remaining_lattice_columns

        old = moved_lattice()
        backup = deepcopy(old)
        self.assertIn(4, remaining_lattice_columns(old))
        extended = extend_form_local_lattice(old, 4, .81)
        self.assertEqual(old, backup)
        self.assertEqual({key: value for key, value in extended[FORM_PLANE_LOCAL_LATTICE].items()
                          if key != 'second_column'}, old[FORM_PLANE_LOCAL_LATTICE])
        first, second = surface(old), surface(extended)
        for u in (0., .19, .31, .76, .9, 1.):
            for v in (0., .24, .52, .81, .93, 1.):
                self.assert_point(sample(first, u, v), sample(second, u, v))
        moved = move_form_lattice_poles(extended, [('second_column', 4, [0., 0., .2])])
        self.assertEqual(moved[FORM_PLANE_LOCAL_LATTICE]['column'], old[FORM_PLANE_LOCAL_LATTICE]['column'])
        self.assertFalse(remaining_lattice_columns(extended))
        for args, column, at in ((extended, 4, .9), (old, 0, .81), (old, 4, .52)):
            with self.assertRaises(ValueError):
                extend_form_local_lattice(args, column, at)
        self.assertEqual(old, backup)

    def test_four_invalid_joint_vectors_get_one_explicitly_shorter_fraction(self):
        from UI.model.form_plane_local_lattice import extend_form_local_lattice

        original = extend_form_local_lattice(moved_lattice(), 4, .81)
        backup = deepcopy(original)
        vectors = [('first_row', 2, [35., 0., 1.]), ('second_row', 3, [-20., 12., -2.]),
                   ('column', 3, [0., -40., .5]), ('second_column', 4, [15., 30., -.8])]
        with self.assertRaises(FormPlaneProjectionError):
            move_form_lattice_poles(original, vectors)
        reduced = reduce_form_lattice_movement(original, vectors)
        self.assertGreater(reduced.fraction, .01)
        self.assertLess(reduced.fraction, .99)
        expected = deepcopy(original)
        record = expected[FORM_PLANE_LOCAL_LATTICE]
        for field, (_, index, shift) in zip((*record['rows'], record['column'], record['second_column']),
                                            vectors, strict=True):
            offsets = field['offsets_xyz']
            offsets[index] = [value + reduced.fraction * delta
                              for value, delta in zip(offsets[index], shift, strict=True)]
        self.assertEqual(reduced.proposal, expected)
        self.assertEqual(original, backup)
        self.assertTrue(reduced.surface.face.is_valid)


def extended_lattice_base():
    base = lattice_base()
    base['spans'] = [3, 3]
    base['heights'] = [.18 * ((i * 3 + j * 2) % 4) for j in range(6) for i in range(6)]
    return base


def six_field_lattice():
    from UI.model.form_plane_local_lattice import extend_lattice_sequence
    start = insert_form_local_lattice(extended_lattice_base(), rows=((0, .21), (5, .76)),
                                      column=0, v_at=.52, second_column=(5, .81))
    first = extend_lattice_sequence(start, 'U', 1, .43)
    return extend_lattice_sequence(first, 'V', 4, .24)


class ExtendedFormLatticeTest(TestCase):
    assert_point = FormPlaneLocalLatticeTest.assert_point
    def test_six_fields_preserve_native_geometry_and_independent_authored_labels(self):
        from UI.model.form_plane_local_lattice import extend_lattice_sequence, lattice_records
        source = extended_lattice_base()
        four = insert_form_local_lattice(source, rows=((0, .21), (5, .76)), column=0, v_at=.52,
                                         second_column=(5, .81))
        four = move_form_lattice_poles(four, [('first_row', 2, [.05, -.03, .22]),
                                             ('second_column', 4, [-.04, .02, -.18])])
        old = deepcopy(four)
        five = extend_lattice_sequence(four, 'U', 1, .43)
        six = extend_lattice_sequence(five, 'V', 4, .24)
        self.assertEqual(four, old)
        expected = dict(lattice_records(old[FORM_PLANE_LOCAL_LATTICE]))
        self.assertEqual({key: record for key, record in lattice_records(six[FORM_PLANE_LOCAL_LATTICE]).items()
                          if key in expected}, expected)
        a, b = surface(four), surface(six)
        for u in (0., .21, .43, .76, .9, 1.):
            for v in (0., .24, .52, .81, .94, 1.):
                self.assert_point(sample(a, u, v), sample(b, u, v))
        moved = move_form_lattice_poles(six, [('row_3', 3, [.02, .03, -.29]),
                                            ('column_3', 3, [-.04, .04, .32])])
        row = insert_local_knot(source, 1, .43)
        row['local_row']['offsets'][3] = -.29
        row['local_row']['offsets_uv'] = [[0., 0.] for _ in row['local_row']['offsets']]
        row['local_row']['offsets_uv'][3] = [.02, .03]
        column = set_local_form_column_pole(insert_local_column_knot(source, 4, .24), 3, [-.04, .04, .32])
        src, row_s, col_s, out = (surface(x) for x in (source, row, column, moved))
        for u in (0., .15, .55, .81, 1.):
            for v in (0., .22, .42, .78, 1.):
                self.assert_point(sample(out, u, v), sample(a, u, v) + sample(row_s, u, v)
                                  + sample(col_s, u, v) - sample(src, u, v) * 2.)
        coarse, sequences = authored_lattice_controls(moved)
        self.assertEqual(coarse, form_chart(source).control_rows)
        self.assertEqual(tuple(key for key, _ in sequences),
                         ('first_row', 'second_row', 'column', 'second_column', 'row_3', 'column_3'))
        self.assertEqual(sequences[-2][1], form_chart(row).control_rows[1])
        self.assertEqual(sequences[-1][1], form_chart(column).local_column.poles)

    def test_distinct_owners_and_station_budget(self):
        from UI.model.form_plane_local_lattice import extend_lattice_sequence, remaining_lattice_sequences
        six = six_field_lattice()
        backup = deepcopy(six)
        self.assertEqual(remaining_lattice_sequences(six, 'U'), (4,))
        self.assertEqual(remaining_lattice_sequences(six, 'V'), (1,))
        for axis, index, station in (('U', 1, .84), ('V', 4, .33), ('V', 1, .52),
                                     ('U', 4, .43), ('U', 2, .19), ('X', 1, .42)):
            with self.subTest(axis=axis, index=index, station=station), self.assertRaises(ValueError):
                extend_lattice_sequence(six, axis, index, station)
        seven = extend_lattice_sequence(six, 'U', 4, .91)
        eight = extend_lattice_sequence(seven, 'V', 1, .12)
        self.assertFalse(remaining_lattice_sequences(eight, 'U'))
        self.assertFalse(remaining_lattice_sequences(eight, 'V'))
        self.assertEqual(six, backup)

    def test_extended_archive_requires_885_and_retains_all_six_fields(self):
        from UI.model.form_plane_local_lattice import FORM_PLANE_EXTENDED_LATTICE_ARCHIVE
        args = move_form_lattice_poles(six_field_lattice(), [(key, 2, [.01, .02, .15])
                                    for key in ('first_row', 'second_row', 'column', 'second_column', 'row_3', 'column_3')])
        form = Feature.create('Шесть локальных рядов', FORM_PLANE_KIND, args)
        output = Feature.create('Связанная поверхность', FORM_PLANE_OUTPUT_KIND, {}, form.id)
        graph = FeatureGraph([form, output])
        with TemporaryDirectory() as work:
            fresh, old = (Path(work, name) for name in ('lattice6.fcad', 'older.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], FORM_PLANE_EXTENDED_LATTICE_ARCHIVE)
            rewrite_manifest(fresh, old, lambda m: m.update(version=877))
            with self.assertRaisesRegex(ValueError, 'Unsupported Form archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        original, linked = (loaded.results[item.id].face for item in (form, output))
        self.assertFalse(original.wrapped.IsPartner(linked.wrapped))
        for u, v in ((.21, .22), (.4, .57), (.84, .93)):
            self.assert_point(original.position_at(u, v), linked.position_at(u, v))
        self.assertNotEqual(move_form_lattice_poles(args, [('column_3', 3, [0., 0., .2])]), args)

    def test_six_field_joint_reduction_keeps_each_vector_and_exact_history(self):
        from UI.model.form_plane_local_lattice import lattice_records
        source = six_field_lattice()
        backup = deepcopy(source)
        movements = [('first_row', 2, [35., 0., 1.]), ('second_row', 3, [-20., 12., -2.]),
                     ('column', 3, [0., -40., .5]), ('second_column', 4, [15., 30., -.8]),
                     ('row_3', 3, [-20., 12., 1.]), ('column_3', 3, [22., -14., -.5])]
        frame = cad.Plane(origin=(5., 6., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        with self.assertRaises(FormPlaneProjectionError):
            move_form_lattice_poles(source, movements)
        reduced = reduce_form_lattice_movement(source, movements, plane=frame)
        self.assertGreater(reduced.fraction, .01)
        self.assertLess(reduced.fraction, .99)
        expected = deepcopy(source)
        records = lattice_records(expected[FORM_PLANE_LOCAL_LATTICE])
        for key, pole, vector in movements:
            offsets = records[key]['offsets_xyz']
            offsets[pole] = [value + reduced.fraction * delta
                             for value, delta in zip(offsets[pole], vector, strict=True)]
        self.assertEqual(reduced.proposal, expected)
        self.assertEqual(source, backup)
        self.assertTrue(reduced.surface.face.is_valid)
        self.assertLessEqual(form_chart(reduced.proposal).projection_bound, .83)
        first = surface(reduced.proposal, frame)
        for u, v in ((.21, .22), (.4, .57), (.84, .93)):
            self.assert_point(sample(first, u, v), reduced.surface.face.position_at(u, v))
