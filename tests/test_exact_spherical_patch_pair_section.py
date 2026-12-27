"""Independent world-space checks for two trimmed spherical support faces."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_spherical_patch_pair_section import (
    exact_spherical_patch_pair_section, ordered_spherical_patch_pair_section, valid_spherical_patch_pair_roles,
)
from test_exact_sphere_pair_section import latitude, reverse, skin


def direction(degrees):
    theta = math.radians(degrees)
    return math.cos(theta), math.sin(theta), 0.


def patch(z, azimuth, width, *, span=(-64., 67.)):
    return skin((0., 0., z), x_axis=direction(azimuth), span=span, turn=width)


def on_shared_circle(degrees):
    x, y, _ = direction(degrees)
    return cad.Vector(4.*x, 4.*y, 3.)


class ExactSphericalPatchPairTest(TestCase):
    def assert_station(self, edge, fraction, degrees):
        self.assertLess((edge.position_at(fraction) - on_shared_circle(degrees)).length, 2.e-8)

    def assert_arc(self, arc, start, stop, roles):
        self.assertEqual(arc.edge.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(arc.edge.is_closed)
        self.assertEqual((arc.start_role, arc.end_role), roles)
        self.assertAlmostEqual(arc.edge.length, 4.*math.radians(stop - start), places=9)
        for fraction in (0., .19, .52, .87, 1.):
            self.assert_station(arc.edge, fraction, start + (stop - start)*fraction)

    def test_minor_patch_crosses_world_seam_without_splitting_the_circle(self):
        first = patch(0., -35., 110.)
        second = skin((0., 0., 6.))
        anchor, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assertEqual(anchor, 'x')
        self.assert_arc(arc, -35., 75., ('first-meridian-start-rising', 'first-meridian-end-rising'))

    def test_swapping_inputs_keeps_the_same_locus_with_reversed_direction(self):
        first = patch(0., 13., 132.)
        second = skin((0., 0., 6.))
        _, (forward,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        _, (backward,) = exact_spherical_patch_pair_section(second, first, direction_axis='x')
        self.assertEqual((backward.start_role, backward.end_role),
                         ('second-meridian-end-falling', 'second-meridian-start-falling'))
        for fraction in (0., .17, .51, .76, 1.):
            self.assertLess((forward.edge.position_at(fraction)
                             - backward.edge.position_at(1.-fraction)).length, 2.e-8)

    def test_two_patches_clip_to_exact_ownership_on_different_faces(self):
        first = patch(0., -31., 120.)
        second = patch(6., 22., 104.)
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assert_arc(arc, 22., 89., ('second-meridian-start-rising', 'first-meridian-end-rising'))

    def test_oblique_patch_loses_different_ends_at_a_latitude_and_a_meridian(self):
        first = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.),
                     span=(latitude(-4.6), latitude(2.)), turn=55.)
        second = skin((0., 0., 6.))
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        start = 60.
        stop = 180. - math.degrees(math.asin(3. / (4.*math.tan(math.radians(55.)))))
        self.assert_arc(arc, start, stop, ('first-upper-falling', 'first-meridian-end-rising'))
        self.assertAlmostEqual(arc.edge.position_at(0.).X, 2., places=10)
        self.assertAlmostEqual(arc.edge.position_at(1.).Y, 3. / math.tan(math.radians(55.)), places=10)

    def test_major_patch_crosses_seam_as_one_long_arc_not_opposite_ray_fragments(self):
        first, second = patch(0., -40., 220.), skin((0., 0., 6.))
        anchor, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assertEqual(anchor, 'x')
        self.assert_arc(arc, -40., 180., ('first-meridian-start-rising', 'first-meridian-end-rising'))
        self.assertGreater(arc.edge.length, 4.*math.pi)
        # The opposite rays at 140° and zero are real interior stations,
        # not endpoints or source-face boundary ownership transitions.
        for angle in (0., 140.):
            self.assertLess(arc.edge.distance_to(cad.Vertex(*on_shared_circle(angle))), 2.e-8)

    def test_two_major_patches_yield_two_native_arcs_without_aliasing_ownership(self):
        first, second = patch(0., 0., 240.), patch(6., 130., 250.)
        _, arcs = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assertEqual(len(arcs), 2)
        by_start = {part.start_role: part for part in arcs}
        self.assert_arc(by_start['first-meridian-start-rising'], 0., 20.,
                        ('first-meridian-start-rising', 'second-meridian-end-rising'))
        self.assert_arc(by_start['second-meridian-start-rising'], 130., 240.,
                        ('second-meridian-start-rising', 'first-meridian-end-rising'))

    def test_minor_replacement_in_major_complement_does_not_create_a_wrong_arc(self):
        first, second = patch(0., 10., 228.), patch(6., 260., 50.)
        with self.assertRaisesRegex(ValueError, 'no shared circular curve'):
            exact_spherical_patch_pair_section(first, second)

    def test_exact_half_patch_owns_two_distinct_rays_of_one_meridian_plane(self):
        first = patch(0., -37., 180.)
        second = skin((0., 0., 6.))
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assert_arc(arc, -37., 143., ('first-meridian-start-rising', 'first-meridian-end-rising'))
        self.assertAlmostEqual(arc.edge.length, 4.*math.pi, places=9)
        self.assertGreater(arc.edge.distance_to(cad.Vertex(*on_shared_circle(160.))), 1.)

    def test_two_exact_half_windows_keep_crossing_owners_independent(self):
        first = patch(0., 0., 180.)
        second = skin((0., 0., 6.), span=(-90., -20.), turn=180., x_axis=direction(80.))
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assert_arc(arc, 80., 180., ('second-meridian-start-rising', 'first-meridian-end-rising'))
        opposite = patch(6., 180., 180.)
        with self.assertRaisesRegex(ValueError, 'ambiguous meridian or latitude boundary'):
            exact_spherical_patch_pair_section(first, opposite)

    def test_exact_half_sector_has_two_meridians_even_without_latitude_edges(self):
        first = skin((0., 0., 0.), x_axis=direction(23.), turn=180.)
        second = skin((0., 0., 6.))
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assert_arc(arc, 23., 203., ('first-meridian-start-rising', 'first-meridian-end-rising'))

    def test_pole_to_pole_sector_retains_major_circle_arc_without_pole_edges(self):
        first = skin((0., 0., 0.), span=(-90., 90.), x_axis=direction(-31.), turn=232.)
        second = skin((0., 0., 6.))
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        self.assert_arc(arc, -31., 201., ('first-meridian-start-rising', 'first-meridian-end-rising'))

    def test_single_pole_patches_clip_shared_circle_between_native_meridians(self):
        north = skin((0., 0., 0.), span=(20., 90.), x_axis=direction(-31.), turn=123.)
        south = skin((0., 0., 6.), span=(-90., -20.), x_axis=direction(6.), turn=140.)
        _, (arc,) = exact_spherical_patch_pair_section(north, south, direction_axis='x')
        self.assert_arc(arc, 6., 92., ('second-meridian-start-rising', 'first-meridian-end-rising'))

    def test_oblique_polar_patch_clips_at_its_one_latitude_and_actual_meridian(self):
        first = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.),
                     span=(latitude(1.5), 90.), turn=65.)
        second = skin((0., 0., 6.))
        _, (arc,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        start = math.degrees(math.asin(3. / (4.*math.tan(math.radians(65.)))))
        stop = math.degrees(math.acos(1.5/4.))
        self.assert_arc(arc, start, stop, ('first-meridian-end-falling', 'first-lower-falling'))
        self.assertAlmostEqual(arc.edge.position_at(1.).X, 1.5, places=9)

    def test_true_intersection_through_a_trimmed_pole_refuses_branch_identity(self):
        for span in ((latitude(1.5), 90.), (-90., 90.)):
            first = skin((0., 0., 0.), axis=(1., 0., 0.), x_axis=(0., 1., 0.), span=span, turn=90.)
            second = skin((5., 0., 5.))
            pole = cad.Vertex(5., 0., 0.)
            self.assertAlmostEqual(first.distance_to(pole), 0., places=9)
            self.assertAlmostEqual(second.distance_to(pole), 0., places=9)
            with self.subTest(span=span), self.assertRaisesRegex(ValueError, 'away from a trimmed pole'):
                exact_spherical_patch_pair_section(first, second)

    def test_inactive_pole_does_not_replace_a_real_empty_latitude_cut(self):
        first = skin((0., 0., 0.), span=(latitude(3.6), 90.), turn=120.)
        second = skin((0., 0., 6.))
        with self.assertRaisesRegex(ValueError, 'no shared circular curve'):
            exact_spherical_patch_pair_section(first, second)

    def test_reversed_topology_orientation_and_rigid_motion_keep_direction(self):
        first = patch(0., -39., 99.)
        second = patch(6., -19., 133.)
        anchor, (original,) = exact_spherical_patch_pair_section(first, second, direction_axis='x')
        rotation = cad.Axis((2., 4., 1.), (1., -2., 3.))
        shift = cad.Vector(-13., 8., 23.)

        def transform(item):
            return item.rotate(rotation, 37.).translate(shift)

        saved, (moved,) = exact_spherical_patch_pair_section(transform(reverse(first)), transform(reverse(second)),
                                                            direction_axis=anchor)
        self.assertEqual(saved, anchor)
        self.assertEqual((moved.start_role, moved.end_role), (original.start_role, original.end_role))
        for fraction in (0., .21, .56, .92, 1.):
            want = transform(cad.Vertex(*original.edge.position_at(fraction))).center()
            self.assertLess((moved.edge.position_at(fraction) - want).length, 2.e-8)

    def test_disjoint_native_windows_do_not_admit_the_opposite_rays(self):
        first, second = patch(0., 5., 60.), patch(6., 165., 72.)
        with self.assertRaisesRegex(ValueError, 'no shared circular curve'):
            exact_spherical_patch_pair_section(first, second)

    def test_near_coincident_trim_events_are_not_guessed(self):
        first = patch(0., 13., 110.)
        second = patch(6., 13.00000001, 128.)
        with self.assertRaisesRegex(ValueError, 'ambiguous meridian or latitude boundary'):
            exact_spherical_patch_pair_section(first, second)

    def test_old_periodic_mode_and_near_coincident_meridians_remain_separate(self):
        second = skin((0., 0., 6.))
        with self.assertRaisesRegex(ValueError, 'at least one spherical patch'):
            exact_spherical_patch_pair_section(skin((0., 0., 0.)), second)
        for width in (.4, 359.7):
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, 'separated from each other'):
                exact_spherical_patch_pair_section(patch(0., 0., width), second)
        with self.assertRaisesRegex(ValueError, 'cross away from tangency'):
            exact_spherical_patch_pair_section(patch(0., -30., 80.), skin((0., 0., 10.)))


class SphericalPatchPairReplayTest(TestCase):
    @staticmethod
    def band(low=1., high=3.2):
        return skin((0., 0., 6.), axis=(0., 1., 0.), x_axis=(1., 0., 0.),
                    span=(latitude(low), latitude(high)))

    def test_saved_order_survives_body_parameter_edits_and_preserves_directed_endpoints(self):
        first = patch(0., 7., 166.)
        anchor, roles, arcs = ordered_spherical_patch_pair_section(first, self.band(), anchor='x')
        self.assertEqual(anchor, 'x')
        self.assertEqual(roles, ['second-lower-rising>second-upper-rising',
                                 'second-upper-falling>second-lower-falling'])
        self.assertGreater(arcs[0].center().X, 0.)
        self.assertLess(arcs[1].center().X, 0.)

        # Replay the authored order, not whatever world order a rebuild
        # produces after edits. Endpoints must follow the edited real rims.
        desired = roles[::-1]
        replayed, names, revised = ordered_spherical_patch_pair_section(first, self.band(1.4, 3.1),
                                                                       anchor=anchor, roles=desired)
        self.assertEqual(replayed, anchor)
        self.assertEqual(names, desired)
        self.assertLess(revised[0].center().X, 0.)
        self.assertGreater(revised[1].center().X, 0.)
        for arc, (y0, y1), side in zip(revised, ((3.1, 1.4), (1.4, 3.1)), (-1, 1), strict=True):
            for fraction, y in ((0., y0), (1., y1)):
                expect = cad.Vector(side * math.sqrt(16.-y*y), y, 3.)
                self.assertLess((arc.position_at(fraction)-expect).length, 2.e-8)
            self.assertAlmostEqual(arc.length, 4.*(math.asin(3.1/4.)-math.asin(1.4/4.)), places=9)

    def test_two_major_arc_roles_survive_ordered_replay_after_meridian_edits(self):
        first, second = patch(0., 0., 240.), patch(6., 130., 250.)
        anchor, roles, edges = ordered_spherical_patch_pair_section(first, second, anchor='x')
        self.assertEqual(len(edges), 2)
        revised_first = patch(0., 0., 245.)
        revised_second = patch(6., 126., 258.)
        _, new_roles, updated = ordered_spherical_patch_pair_section(
            revised_first, revised_second, anchor=anchor, roles=roles[::-1])
        self.assertEqual(new_roles, roles[::-1])
        expected = {'first-meridian-start-rising': (0., 24.),
                    'second-meridian-start-rising': (126., 245.)}
        for role, edge in zip(new_roles, updated, strict=True):
            for t, degree in enumerate(expected[role.partition('>')[0]]):
                self.assertLess((edge.position_at(float(t))-on_shared_circle(degree)).length, 2.e-8)

    def test_existing_arc_replays_smoothly_through_exactly_opposite_meridians(self):
        second = skin((0., 0., 6.))
        azimuth = -23.
        anchor, roles, _ = ordered_spherical_patch_pair_section(patch(0., azimuth, 178.), second, anchor='x')
        self.assertEqual(roles, ['first-meridian-start-rising>first-meridian-end-rising'])
        for width in (179.8, 180.-1.e-7, 180., 180.+1.e-7, 180.2, 182.):
            with self.subTest(width=width):
                _, saved, (arc,) = ordered_spherical_patch_pair_section(
                    patch(0., azimuth, width), second, anchor=anchor, roles=roles)
                self.assertEqual(saved, roles)
                self.assertAlmostEqual(arc.length, 4.*math.radians(width), places=9)
                self.assertFalse(arc.is_closed)
                for fraction in (0., .28, .62, 1.):
                    angle = azimuth + width*fraction
                    self.assertLess((arc.position_at(fraction)-on_shared_circle(angle)).length, 2.e-8)
                    theta = math.radians(angle)
                    self.assertGreater(arc.tangent_at(fraction).dot(cad.Vector(-math.sin(theta), math.cos(theta), 0.)),
                                       1.-1.e-10)

    def test_losing_one_arc_does_not_silently_attach_to_the_remaining_arc(self):
        first = patch(0., 7., 166.)
        band = self.band()
        anchor, roles, _ = ordered_spherical_patch_pair_section(first, band, anchor='x')
        truncated = patch(0., 7., 87.)
        _, actual, arcs = ordered_spherical_patch_pair_section(truncated, band, anchor=anchor)
        self.assertEqual(actual, roles[:1])
        self.assertEqual(len(arcs), 1)
        with self.assertRaisesRegex(ValueError, 'lost or changed a reviewed boundary branch'):
            ordered_spherical_patch_pair_section(truncated, band, anchor=anchor, roles=roles)

    def test_replay_never_falls_back_to_generic_or_periodic_sections(self):
        first, second = patch(0., 16., 80.), skin((0., 0., 6.))
        anchor, roles, _ = ordered_spherical_patch_pair_section(first, second, anchor='x')
        self.assertTrue(valid_spherical_patch_pair_roles(roles, [{'closed': False, 'types': ['CIRCLE']}]))
        for unsupported in (patch(0., 16., .4), skin((0., 0., 0.)), patch(0., 16., 120., span=(-60., 10.))):
            with self.subTest(unsupported=unsupported), self.assertRaisesRegex(ValueError, 'lost or changed'):
                ordered_spherical_patch_pair_section(unsupported, second, anchor=anchor, roles=roles)
        with self.assertRaisesRegex(ValueError, 'lost or changed'):
            ordered_spherical_patch_pair_section(first, second, anchor='absent', roles=roles)

    def test_recipe_rejects_duplicate_contacts_wrong_directions_and_fitted_topology(self):
        start = 'first-meridian-start-rising'
        end = 'second-upper-rising'
        good = f'{start}>{end}'
        other = 'second-upper-falling>first-meridian-start-falling'
        self.assertTrue(valid_spherical_patch_pair_roles([good, other]))
        for wrong in ([good, good], [f'{start}>{start}'], [f'{end}>{start}'], ['whole', good],
                      [f'{start}>third-upper-rising'], [f'{start}>first-meridian-end-falling'],
                      [f'{start}>{end}>second-upper-rising'], [], (good,)):
            with self.subTest(wrong=wrong):
                self.assertFalse(valid_spherical_patch_pair_roles(wrong))
        self.assertFalse(valid_spherical_patch_pair_roles([good], [{'closed': False, 'types': ['BSPLINE']}]))
        self.assertFalse(valid_spherical_patch_pair_roles(['whole'], [{'closed': False, 'types': ['CIRCLE']}]))
        self.assertTrue(valid_spherical_patch_pair_roles(['whole'], [{'closed': True, 'types': ['CIRCLE']}]))
