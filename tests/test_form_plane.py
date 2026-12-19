"""Form Plane chart, exact native extraction and saved local topology contracts."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, build_form_plane, form_chart, form_extension_side, insert_global_form_edge, slide_regular_form_edge,
    symmetrize_cage,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def settings():
    return dict(origin=[1., 2., 3.], span=[20., 40.], spans=[2, 3],
                heights=[(i * i % 23) * .3 for i in range(30)])


def local_insertion(args, lift=0.):
    return {**args, 'local_row': {'row': 1, 'at': .37, 'offsets': [0., 0., lift, 0., 0., 0.]}}


def surface(args, plane=None):
    return BRep_Tool.Surface_s(build_form_plane(args, plane).face.wrapped)


def host_viewport_forms(owner):
    from PySide6 import QtWidgets
    """Use the real operation overlay in a minimal, OpenGL-independent Qt frame."""
    from UI.main.model_browser import ModelBrowser
    from UI.main.operation_panel import OperationPanel
    from UI.main.panel_inputs import PanelInputs

    frame = QtWidgets.QFrame(owner.window)
    owner.viewport = frame
    owner.window.setCentralWidget(frame)
    owner.window.resize(840, 470)
    owner.navigation_cube = QtWidgets.QFrame(frame)
    owner.navigation_cube.setGeometry(700, 12, 120, 118)
    owner.navigation_cube.set_rotatable = lambda _enabled: None
    panel = owner.operation_panel = OperationPanel(frame)
    panel.navigation_size = lambda: (owner.navigation_cube.width(), owner.navigation_cube.height())
    layout = QtWidgets.QVBoxLayout(panel)
    layout.setContentsMargins(1, 1, 1, 1)
    layout.setSpacing(0)
    owner.operation_title = panel.title = QtWidgets.QToolButton(panel)
    panel.title.setCheckable(True)
    panel.title.setChecked(True)
    panel.title.setText('Operation')
    layout.addWidget(panel.title)
    owner.operation_scroll = panel.scroll = QtWidgets.QScrollArea(panel)
    panel.scroll.setWidgetResizable(True)
    panel.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    panel.scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
    owner.operation_content = panel.content = QtWidgets.QWidget()
    body_layout = QtWidgets.QVBoxLayout(panel.content)
    body_layout.setContentsMargins(0, 0, 0, 0)
    panel.scroll.setWidget(panel.content)
    layout.addWidget(panel.scroll, 1)
    panel.footer = QtWidgets.QWidget(panel)
    QtWidgets.QVBoxLayout(panel.footer)
    layout.addWidget(panel.footer)
    panel.footer.hide()
    panel.title.toggled.connect(panel.scroll.setVisible)
    panel.title.toggled.connect(panel.queue_reposition)
    panel.content.installEventFilter(panel)
    panel.hide()
    owner.panel_inputs = PanelInputs(owner)
    owner.model_browser = ModelBrowser(frame)
    owner.model_browser.hide()
    owner.shortcuts = []
    owner.window.show()
    return frame


class FormPlaneTest(unittest.TestCase):
    def assertPoint(self, first, second, tol=1.e-9):
        self.assertLessEqual(first.Distance(second), tol)

    def test_baked_symmetry_pairs_native_geometry_in_both_support_directions(self):
        args = settings()
        args['offsets_uv'] = [[.1 if i == 7 else 0., -.12 if i == 12 else 0.] for i in range(30)]
        original = deepcopy(args)
        for axis in ('u', 'v'):
            for side in ('lower', 'upper', 'average'):
                result = symmetrize_cage(args, axis, side)
                exact = surface(result)
                for u, v in ((.1, .2), (.7, .8), (.5, .5), (0., 1.)):
                    a = exact.Value(u, v)
                    b = exact.Value(1. - u, v) if axis == 'u' else exact.Value(u, 1. - v)
                    self.assertAlmostEqual(a.Z(), b.Z(), places=9)
                    if axis == 'u':
                        self.assertAlmostEqual(a.X() + b.X(), 22., places=9)
                        self.assertAlmostEqual(a.Y(), b.Y(), places=9)
                    else:
                        self.assertAlmostEqual(a.Y() + b.Y(), 44., places=9)
                        self.assertAlmostEqual(a.X(), b.X(), places=9)
        self.assertEqual(args, original)

    def test_symmetry_preserves_source_controls_and_refuses_asymmetric_refinement(self):
        args = settings()
        revised = symmetrize_cage(args, 'u', 'lower')
        for row in range(6):
            offset = 5 * row
            self.assertEqual(revised['heights'][offset:offset + 5],
                             [args['heights'][offset + i] for i in (0, 1, 2, 1, 0)])
        asymmetric = insert_global_form_edge(args, 'u', .37)
        with self.assertRaisesRegex(ValueError, 'symmetric knots'):
            symmetrize_cage(asymmetric, 'u', 'average')
        self.assertEqual(symmetrize_cage(asymmetric, 'v', 'upper')['global_knots'], asymmetric['global_knots'])
        with self.assertRaisesRegex(ValueError, 'regular cage'):
            symmetrize_cage(local_insertion(args), 'u', 'average')

    def test_exact_row_insertion_keeps_native_surface_and_adds_only_one_cage_point(self):
        base_args = settings()
        refined_args = local_insertion(base_args)
        chart = form_chart(refined_args)
        self.assertEqual(tuple(map(len, chart.control_rows)), (5, 6, 5, 5, 5, 5))
        self.assertEqual(tuple(map(len, chart.native_rows)), (6,) * 6)
        self.assertEqual(chart.local_support_v, (0., 2 / 3))
        base, refined = surface(base_args), surface(refined_args)
        for u in (0., .14, .37, .499, .5, .82, 1.):
            for v in (0., .13, 1 / 3, 2 / 3, .75, .93, 1.):
                self.assertPoint(base.Value(u, v), refined.Value(u, v))
                self.assertAlmostEqual(refined.Value(u, v).X(), 1. + 20 * u, places=10)
                self.assertAlmostEqual(refined.Value(u, v).Y(), 2. + 40 * v, places=10)

    def test_global_exact_u_and_v_insertion_preserve_world_surface_and_roundtrip(self):
        before = settings()
        before['offsets_uv'] = [[.1 if i == 7 else 0., -.1 if i == 12 else 0.] for i in range(30)]
        form = insert_global_form_edge(insert_global_form_edge(before, 'u', .37), 'v', .74)
        self.assertEqual(form['spans'], [3, 4])
        self.assertEqual(form['global_knots']['u'], [.37, .5])
        self.assertIn(.74, form['global_knots']['v'])
        frame = cad.Plane(origin=(1., -4., 5.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        original, refined = surface(before, frame), surface(form, frame)
        for u in (0., .16, .37, .599, .9, 1.):
            for v in (0., .05, .4, .74, .82, 1.):
                self.assertPoint(original.Value(u, v), refined.Value(u, v))
        with self.assertRaisesRegex(ValueError, 'new knot'):
            insert_global_form_edge(form, 'u', .37)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'form.fcad'
            step = Feature.create('Global edge insertion', FORM_PLANE_KIND, form)
            graph = FeatureGraph([step])
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 151)
            reloaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reloaded.features[0].parameters, form)

    def test_regular_row_slide_moves_poles_toward_neighbors_without_changing_knots(self):
        args = insert_global_form_edge(settings(), 'u', .37)
        base = form_chart(args)
        for axis, index, fraction in (('u', 2, .2), ('v', 2, -.2)):
            changed = form_chart(slide_regular_form_edge(args, axis, index, fraction))
            self.assertEqual(changed.u_knots, base.u_knots)
            self.assertEqual(changed.v_knots, base.v_knots)
            for j, row in enumerate(base.native_rows):
                for i, pole in enumerate(row):
                    if (i if axis == 'u' else j) != index:
                        self.assertEqual(changed.native_rows[j][i], pole)
                        continue
                    a, b = (j, i + 1) if axis == 'u' else (j - 1, i)
                    neighbor = base.native_rows[a][b]
                    for actual, left, right in zip(changed.native_rows[j][i], pole, neighbor, strict=True):
                        self.assertAlmostEqual(actual, left * .8 + right * .2)
        with self.assertRaisesRegex(ValueError, 'not a boundary'):
            slide_regular_form_edge(args, 'u', 0, .2)

    def test_v_crease_tracks_a_full_native_isoparametric_line_and_uncrease_restores(self):
        base = insert_global_form_edge(settings(), 'v', .41)
        creased = {**base, 'crease': {'at': .41, 'angle': 14., 'axis': 'v'}}
        model = form_chart(creased)
        self.assertEqual(model.crease_v, .41)
        self.assertEqual(model.v_knots.count(.41), 3)
        old, new = surface(base), surface(creased)
        for u in (0., .1, .39, .68, 1.):
            self.assertPoint(old.Value(u, .31), new.Value(u, .31))
            self.assertPoint(old.Value(u, .41), new.Value(u, .41))
            self.assertGreater(new.Value(u, .7).Z(), old.Value(u, .7).Z())
        restored = dict(creased)
        restored.pop('crease')
        self.assertPoint(old.Value(.42, .7), surface(restored).Value(.42, .7))
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'crease-v.fcad'
            step = Feature.create('V crease', FORM_PLANE_KIND, creased)
            graph = FeatureGraph([step])
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 151)
            self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].features[-1].parameters, creased)

    def test_lift_has_strictly_local_support_even_in_a_rotated_datum_frame(self):
        frame = cad.Plane(origin=(2., 1., -4.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        flat = surface(local_insertion(settings()), frame)
        bump = surface(local_insertion(settings(), 4.), frame)
        for u in (0., .15, .55, 1.):
            for v in (2 / 3, .9, 1.):
                self.assertPoint(flat.Value(u, v), bump.Value(u, v))
        x = flat.Value(.38, .35)
        y = bump.Value(.38, .35)
        world_delta = cad.Vector(y.Coord()) - cad.Vector(x.Coord())
        amount = world_delta.dot(frame.z_dir)
        self.assertGreater(amount, .01)
        self.assertLess((world_delta - frame.z_dir * amount).length, 1.e-9)

    def test_rejects_bad_knots_global_row_and_nonfinite_offsets(self):
        valid = local_insertion(settings())
        for key, value in (('at', .5), ('row', 2), ('offsets', [float('nan')] * 6)):
            args = deepcopy(valid)
            args['local_row'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                form_chart(args)
        with self.assertRaises(ValueError):
            form_chart({**settings(), 'spans': [True, 3]})

    def test_closed_archive_roundtrip_keeps_one_native_surface_and_editable_local_row(self):
        settings_before = local_insertion(settings(), 3.)
        step = Feature.create('Plane', FORM_PLANE_KIND, settings_before)
        before = FeatureGraph([step])
        self.assertIsNone(before.latest_solid)
        self.assertEqual(before.results[step.id].operation, FORM_PLANE_KIND)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'local-spline.fcad')
            save_snapshot(path, None, [], [], feature_graph=before)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 151)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[0].parameters, settings_before)
        want = BRep_Tool.Surface_s(before.results[step.id].face.wrapped)
        got = BRep_Tool.Surface_s(restored.results[step.id].face.wrapped)
        self.assertPoint(want.Value(.37, .3), got.Value(.37, .3))

    def test_face_rotate_scale_and_translate_move_only_the_selected_four_poles(self):
        from UI.model.form_plane import cage_selection, transform_cage

        args = settings()
        chart = form_chart(args)
        selected = set(cage_selection(chart, 1, 1, 'face'))
        self.assertEqual(selected, {(1, 1), (1, 2), (2, 1), (2, 2)})
        result = transform_cage(args, 1, 1, 'face', translation=(.05, -.05, 2.),
                                rotation_axis='z', degrees=2., factor=1.02)
        changed = form_chart(result)
        for j, (old, new) in enumerate(zip(chart.control_rows, changed.control_rows, strict=True)):
            for i, (a, b) in enumerate(zip(old, new, strict=True)):
                if (j, i) in selected:
                    self.assertGreater(b[2] - a[2], 1.9)
                else:
                    self.assertEqual(a, b)
        self.assertNotIn('offsets_uv', args)
        self.assertTrue(build_form_plane(result).face.is_valid)

    def test_rejects_projection_fold_or_uncertified_cross_row_selection(self):
        from UI.model.form_plane import transform_cage

        args = settings()
        with self.assertRaisesRegex(ValueError, 'folding'):
            transform_cage(args, 1, 1, 'vertex', translation=(30., 0., 0.),
                           rotation_axis='x', degrees=0., factor=1.)
        self.assertNotIn('offsets_uv', args)
        args = local_insertion(settings())
        options = dict(translation=(0., 0., .3), rotation_axis='x', degrees=0., factor=1.)
        with self.assertRaisesRegex(ValueError, 'locally refined'):
            transform_cage(args, 1, 1, 'face', **options)
        refined = transform_cage(args, 1, 2, 'u_edge', **options)
        for value in refined['local_row']['offsets'][2:4]:
            self.assertAlmostEqual(value, .3)
        self.assertEqual(refined['heights'], args['heights'])

    def test_simple_local_insertion_and_slide_are_bounded_by_the_selected_row_support(self):
        from UI.model.form_plane import insert_local_knot, slide_local_knot

        args = settings()
        exact = insert_local_knot(args, 1, .37, mode='exact')
        simple = insert_local_knot(args, 1, .37, mode='simple')
        self.assertTrue(any(simple['local_row']['offsets']))
        moved = slide_local_knot(simple, .62)
        self.assertEqual(moved['local_row']['offsets'], simple['local_row']['offsets'])
        self.assertEqual(simple['local_row']['at'], .37)
        base = surface(args)
        for edited in (exact, simple, moved):
            after = surface(edited)
            self.assertPoint(base.Value(.42, .83), after.Value(.42, .83))
        self.assertGreater(surface(simple).Value(.33, .3).Distance(surface(moved).Value(.33, .3)), 1.e-5)
        with self.assertRaises(ValueError):
            slide_local_knot(moved, .5)

    def test_crease_is_an_exact_reversible_c0_hinge_even_on_an_existing_knot(self):
        import math

        args = local_insertion(settings(), 1.)
        before = surface(args)
        crease = {**args, 'crease': {'at': .5, 'angle': 15.}}
        after = surface(crease)
        epsilon = 1.e-7
        derivative = 20. * math.tan(math.radians(15.))
        for v in (0., .3, .7, 1.):
            self.assertPoint(before.Value(.4, v), after.Value(.4, v))
            self.assertAlmostEqual(after.Value(.7, v).Z() - before.Value(.7, v).Z(), .2 * derivative, places=8)
            lhs = (after.Value(.5, v).Z() - after.Value(.5 - epsilon, v).Z()) / epsilon
            rhs = (after.Value(.5 + epsilon, v).Z() - after.Value(.5, v).Z()) / epsilon
            self.assertAlmostEqual(rhs - lhs, derivative, places=4)
        self.assertEqual(form_chart(crease).u_knots.count(.5), 3)
        uncreased = dict(crease)
        del uncreased['crease']
        self.assertPoint(before.Value(.7, .4), surface(uncreased).Value(.7, .4))

    def test_crossing_and_parallel_creases_are_independently_reversible(self):
        import math

        base = settings()
        first = {'at': .25, 'angle': 10.}
        second = {'at': .5, 'angle': -8., 'axis': 'v'}
        third = {'at': .75, 'angle': 14.}
        saved = {**base, 'creases': [first, second, third]}
        model = form_chart(saved)
        self.assertEqual(model.crease_stations, (('u', .25), ('v', .5), ('u', .75)))
        self.assertEqual([model.u_knots.count(at) for at in (.25, .75)], [3, 3])
        self.assertEqual(model.v_knots.count(.5), 3)
        old, all_lines = surface(base), surface(saved)
        remaining = surface({**base, 'creases': [first, third]})
        for u, v in ((.1, .2), (.25, .5), (.4, .7), (.75, .3), (.88, .9), (1., 1.)):
            native, changed, removed = old.Value(u, v), all_lines.Value(u, v), remaining.Value(u, v)
            self.assertAlmostEqual(native.X(), changed.X(), places=9)
            self.assertAlmostEqual(native.Y(), changed.Y(), places=9)
            dv = 40. * math.tan(math.radians(-8.)) * max(0., v - .5)
            du = 20. * sum(math.tan(math.radians(spec['angle'])) * max(0., u - spec['at'])
                           for spec in (first, third))
            self.assertAlmostEqual(changed.Z() - native.Z(), du + dv, places=9)
            self.assertAlmostEqual(changed.Z() - removed.Z(), dv, places=9)
        self.assertEqual(base, settings())
        with self.assertRaisesRegex(ValueError, 'must be separated'):
            form_chart({**base, 'creases': [first, first]})
        with self.assertRaisesRegex(ValueError, 'uncreased'):
            insert_global_form_edge(saved, 'u', .4)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'crossing-creases.fcad'
            step = Feature.create('Crossing creases', FORM_PLANE_KIND, saved)
            graph = FeatureGraph([step])
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 193)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.features[-1].parameters, saved)
            replayed = BRep_Tool.Surface_s(restored.results[step.id].face.wrapped)
            self.assertPoint(all_lines.Value(.83, .91), replayed.Value(.83, .91))

    def test_cage_topology_picks_follow_edges_and_adjacent_face_strips(self):
        from UI.model.form_plane import adjacent_face_strip, cage_selection, form_pick_sites

        chart = form_chart(settings())
        row = cage_selection(chart, 2, 1, 'u_row')
        self.assertEqual(row, tuple((2, i) for i in range(5)))
        column = cage_selection(chart, 1, 3, 'v_col')
        self.assertEqual(column, tuple((j, 3) for j in range(6)))
        self.assertEqual(adjacent_face_strip((1, 1), (1, 2)), 'faces_u')
        self.assertEqual(adjacent_face_strip((1, 1), (2, 1)), 'faces_v')
        self.assertIsNone(adjacent_face_strip((1, 1), (2, 2)))
        self.assertEqual(len(cage_selection(chart, 1, 3, 'faces_u')), 10)
        self.assertEqual(len(cage_selection(chart, 1, 3, 'faces_v')), 12)
        self.assertEqual(len(form_pick_sites(chart, 'face')), 20)
        local = form_chart(local_insertion(settings()))
        self.assertEqual(len(cage_selection(local, 1, 2, 'u_row')), 6)
        self.assertFalse(form_pick_sites(local, 'v_edge'))

    def test_boundary_extension_preserves_exact_source_and_tangent_continuation(self):
        before = surface(local_insertion(settings(), 1.))
        args = local_insertion(settings(), 1.)
        args['extension'] = 7.
        after = surface(args)
        length = 20.
        end = 1. + args['extension'] / length
        self.assertAlmostEqual(after.Bounds()[1], end)
        self.assertEqual(len(form_chart(args).extension_rows), 6)
        for v in (0., .13, .52, .9, 1.):
            for u in (0., .13, .37, .82, 1.):
                self.assertPoint(before.Value(u, v), after.Value(u, v))
            left = before.Value(1., v)
            right = after.Value(end, v)
            middle = after.Value((1. + end) / 2., v)
            self.assertAlmostEqual(right.X() - left.X(), args['extension'])
            self.assertAlmostEqual(middle.Z(), (left.Z() + right.Z()) / 2., places=9)
            eps = 1.e-7
            d1 = (before.Value(1., v).Z() - before.Value(1. - eps, v).Z()) / eps
            d2 = (after.Value(1. + eps, v).Z() - after.Value(1., v).Z()) / eps
            self.assertAlmostEqual(d1, d2, places=4)
        offsets = [[0., 0.] for _ in range(30)]
        offsets[5][0] = .05
        with self.assertRaisesRegex(ValueError, 'in-plane'):
            form_chart({**args, 'offsets_uv': offsets})

    def test_all_four_boundaries_preserve_source_and_derivative_with_replay(self):
        args = local_insertion(settings(), .7)
        chart = form_chart(args)
        original = surface(args)
        for side in ('u-', 'v+', 'v-', 'u+'):
            with self.subTest(side=side):
                proposal = {**args, 'extension': 3., 'extension_side': side}
                result = surface(proposal)
                axis = 0 if side[0] == 'u' else 1
                positive = side[1] == '+'
                base = float(positive)
                sign = 1. if positive else -1.
                delta = sign * 3. / args['span'][axis]
                self.assertAlmostEqual(result.Bounds()[axis * 2 + int(positive)], base + delta)
                for u in (0., .19, .41, .83, 1.):
                    for v in (0., .29, .57, .92, 1.):
                        self.assertPoint(original.Value(u, v), result.Value(u, v))
                for along in (.11, .33, .77):
                    def point(spline, param):
                        return spline.Value(param, along) if axis == 0 else spline.Value(along, param)

                    joint = point(original, base)
                    end = point(result, base + delta)
                    midpoint = point(result, base + .5 * delta)
                    coord = (joint.X, joint.Y)[axis]()
                    self.assertAlmostEqual((end.X, end.Y)[axis]() - coord, sign * 3., places=8)
                    self.assertAlmostEqual(midpoint.Z(), (joint.Z() + end.Z()) / 2., places=8)
                    eps = 1.e-7
                    before = (joint.Z() - point(original, base - eps * sign).Z()) / eps
                    after = (point(result, base + eps * sign).Z() - joint.Z()) / eps
                    self.assertAlmostEqual(before, after, places=4)
        self.assertEqual(form_extension_side(chart, (0, 1), 'u_edge'), 'v-')
        self.assertEqual(form_extension_side(chart, (3, 0), 'v_edge'), 'u-')
        self.assertEqual(form_extension_side(chart, (5, 1), 'u_row'), 'v+')
        self.assertEqual(form_extension_side(chart, (0, 0), 'vertex', 'u-'), 'u-')
        self.assertIsNone(form_extension_side(chart, (0, 0), 'vertex', 'u+'))
        self.assertIsNone(form_extension_side(chart, (2, 2), 'u_edge'))
        with self.assertRaisesRegex(ValueError, 'boundary and an outward'):
            form_chart({**args, 'extension_side': 'u-'})
        plane = Feature.create('Form', FORM_PLANE_KIND, {**args, 'extension': 3., 'extension_side': 'v-'})
        graph = FeatureGraph([plane])
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'form-extent.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 211)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), graph.to_data())
        reopened_surface = BRep_Tool.Surface_s(reopened.results[plane.id].face.wrapped)
        self.assertAlmostEqual(reopened_surface.Bounds()[2], -.075)

    def test_insert_point_refines_both_directions_exactly_until_pole_is_moved(self):
        args = settings()
        # In a 2x3 clamped lattice, this first interior cell admits both
        # new Greville sites strictly between the original control columns.
        spec = {'cell': [1, 1], 'uv': [.26, .15], 'height': 0.}
        refined_args = {**args, 'interior_point': spec}
        chart = form_chart(refined_args)
        self.assertEqual(len(chart.native_rows), 7)
        self.assertEqual(len(chart.native_rows[0]), 6)
        self.assertIsNotNone(chart.inserted_pole)
        before, refined = surface(args), surface(refined_args)
        for u in (0., .26, .5, .93, 1.):
            for v in (0., .15, .55, 1.):
                self.assertPoint(before.Value(u, v), refined.Value(u, v))
        moved = surface({**args, 'interior_point': {**spec, 'height': 2.}})
        self.assertGreater(moved.Value(.26, .15).Z(), before.Value(.26, .15).Z())
        self.assertPoint(moved.Value(1., 1.), before.Value(1., 1.))

    def test_surface_ribbon_form_panel_cancel_and_finish_leave_no_preview_actors(self):
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtCore, QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.surface_body_scene import SurfaceBodyScene
        from UI.main.surface_ribbon import create_surface_tab
        from UI.main.view_controls import cube_navigation_allowed
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.command_actions = {}
        owner.surface_body_scene = scene = SurfaceBodyScene(plotter)
        manager.timeline_callback = lambda: scene.sync(manager.parametric_graph)
        ribbon = create_surface_tab(owner)
        self.addCleanup(ribbon.close)
        action = owner.command_actions[FORM_PLANE_KIND]

        def run(trigger, accept, *, editing=False):
            errors = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(), 'formPlaneTool')
                    self.assertTrue(cube_navigation_allowed(owner))
                    owner.window.resize(760, 230)
                    app.processEvents()
                    self.assertIn('form-plane-cage', plotter.actors)
                    field = dialog.findChild(QtWidgets.QDoubleSpinBox, 'formPlaneHeight')
                    point = dialog.findChild(QtWidgets.QComboBox, 'formPlanePoint')
                    insert = dialog.findChild(QtWidgets.QPushButton, 'formPlaneInsert')
                    if not editing:
                        insert.click()
                    self.assertFalse(insert.isEnabled())
                    self.assertEqual(point.count(), 6)
                    point.setCurrentIndex(2)
                    self.assertEqual(field.value(), 5. if editing else 0.)
                    field.setValue(8. if editing else 5.)
                    display = dialog.findChild(QtWidgets.QComboBox, 'formPlaneDisplay')
                    display.setCurrentIndex(display.findData('cage'))
                    self.assertNotIn('form-plane-preview', plotter.actors)
                    display.setCurrentIndex(display.findData('smooth'))
                    self.assertNotIn('form-plane-cage', plotter.actors)
                    self.assertIn('form-plane-preview', plotter.actors)
                    box = owner.operation_panel.hosted_buttons[2]
                    viewport = owner.operation_panel.parentWidget()
                    self.assertLessEqual(box.mapTo(viewport, box.rect().bottomRight()).y(), viewport.height())
                    box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            trigger()
            if errors:
                raise errors[0]
            self.assertFalse(any(name.startswith('form-plane-') for name in plotter.actors))

        run(action.trigger, False)
        self.assertIsNone(manager.parametric_graph)
        run(action.trigger, True)
        step, = manager.parametric_graph.features
        self.assertEqual(step.parameters['local_row']['offsets'][2], 5.)
        self.assertIn(step.id, scene.actors)
        run(lambda: owner.edit_feature_settings(step), True, editing=True)
        updated, = manager.parametric_graph.features
        self.assertEqual(updated.id, step.id)
        self.assertEqual(updated.parameters['local_row']['offsets'][2], 8.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[0].parameters, step.parameters)
