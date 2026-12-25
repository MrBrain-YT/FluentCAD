"""Rebase the receiver of exact native ellipse, generator and open conic sections."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

import build123d as cad
import test_exact_cross_cylinder_section as cross
import test_exact_oblique_cylinder_section as oblique
import test_exact_conic_rail_section as rails
import test_exact_open_cone_section as cone
import test_exact_inclined_torus_section as torus
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_face_pair_intersection

def setup(pair):
    if pair in ('cross', 'oblique'):
        fixture = cross if pair == 'cross' else oblique
        graph, first, second, receiver = fixture.fixture()
        flags = {'exact_cross': True} if pair == 'cross' else {'exact_oblique_cross': True}
        link, geometry = make_face_pair_intersection(*cross.selection(graph, first), *cross.selection(graph, second), **flags)
        edge = geometry.edges[0][1]
        ellipse = edge.geom_adaptor().Ellipse()
        frame = {'origin': list(ellipse.Location().Coord()), 'normal': list(ellipse.Axis().Direction().Coord()),
                 'x_dir': list(ellipse.XAxis().Direction().Coord())}
    elif pair == 'rails':
        graph, first, second, receiver = rails.fixture()
        link, geometry = make_face_pair_intersection(*rails.selection(graph, first), *rails.selection(graph, second),
                                                     exact_conic=True)
        a, b = [edge.center() for _, edge in geometry.edges]
        normal = (b-a).normalized()
        frame = {'origin': list(a), 'normal': list(normal), 'x_dir': [0., 0., 1.]}
    else:
        if pair == 'torus':
            graph, first, second, receiver = torus.fixture()
            first_pick, second_pick = torus.selection(graph, first), torus.selection(graph, second, planar=True)
            flags = {'exact_inclined_torus': True}
        else:
            slope = .5 if pair == 'parabola' else 0.
            graph, first, second, receiver = cone.fixture(slope)
            first_pick, second_pick = cone.selection(graph, first), cone.selection(graph, second, slope)
            flags = {'exact_open_cone': True}
        link, geometry = make_face_pair_intersection(*first_pick, *second_pick, **flags)
        plane_face = second_pick[1].faces()[second_pick[3]]
        frame = {'origin': list(plane_face.center()), 'normal': list(plane_face.normal_at())}
    support = Feature.create('Datum through first curve', 'datum_plane', frame)
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(index, [support])
    graph.edit(receiver.id, parameters={'points': {'p': [11., 0.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
                                        'links': [link]})
    return graph, first, second, receiver, support, link, geometry


import test_sketch_redefine_exact_round_pairs as review_checks
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


class RedefineNativeAnalyticSectionsTest(TestCase):
    assert_same_directed_edges = review_checks.RedefineExactRoundPairsTest.assert_same_directed_edges

    def test_exact_native_reference_types_remain_world_fixed_and_outside_profiles(self):
        for kind, native in (('cross', cad.GeomType.ELLIPSE), ('oblique', cad.GeomType.ELLIPSE),
                             ('rails', cad.GeomType.LINE), ('parabola', cad.GeomType.PARABOLA),
                             ('hyperbola', cad.GeomType.HYPERBOLA), ('torus', cad.GeomType.CIRCLE)):
            with self.subTest(kind=kind):
                graph, first, second, receiving, support, recipe, geometry = setup(kind)
                old = graph.results[receiving.id]
                baseline = graph.to_data()
                self.assertIn(support.id, {choice.identifier for choice in compatible_redefine_planes(
                    graph, receiving.id, allow_reorient=True)})
                plan = redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
                retained = plan.graph.results[receiving.id]
                names = tuple(name for name, _ in geometry.edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertEqual(retained.reference_section_curves, set(names))
                self.assertNotIn(names[0], retained.off_plane_edge_names)
                if kind in ('parabola', 'hyperbola', 'torus'):
                    self.assertFalse(retained.off_plane_edge_names)
                else:
                    self.assertTrue(retained.off_plane_edge_names)
                self.assertFalse(retained.unresolved_section_curves)
                self.assertEqual(retained.profile_keys, old.profile_keys)
                self.assertEqual(len(retained.profiles), 1)
                self.assertAlmostEqual(retained.profiles[0].area, math.pi * 1.5**2, places=8)
                for source in (first, second):
                    self.assertEqual(plan.graph.feature_step(source.id), graph.feature_step(source.id))
                link, = plan.graph.feature_step(receiving.id).parameters['links']
                self.assertEqual({key: value for key, value in link.items() if key != 'fallback'}, recipe)
                self.assertEqual(link, graph.feature_step(receiving.id).parameters['links'][0])
                self.assertTrue(all(edge.geom_type == native for _, edge in retained.linked_edges))
                self.assert_same_directed_edges(old.linked_edges, retained.linked_edges)
                self.assertEqual(graph.to_data(), baseline)

    def test_archive_replay_keeps_directed_roles_and_driving_bodies_on_followup_edits(self):
        for kind, movement in (('cross', '.5 mm'), ('rails', '.2 mm')):
            with self.subTest(kind=kind):
                graph, _, _, receiving, support, recipe, _ = setup(kind)
                plan = redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Exact moved receiver.fcad')
                    save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                prior = opened.results[receiving.id]
                endpoints = [p.position_at(.5) for _, p in prior.linked_edges]
                opened.set_parameters({'shift': movement})
                current = opened.results[receiving.id]
                self.assertFalse(current.unresolved_section_curves)
                self.assertEqual(current.profile_keys, prior.profile_keys)
                self.assertEqual(current.reference_section_curves, set(plan.fixed_live_curves))
                self.assertEqual(opened.feature_step(receiving.id).input_id, support.id)
                self.assertEqual(opened.feature_step(receiving.id).parameters['links'][0]['section_roles'],
                                 recipe['section_roles'])
                self.assertGreater(max((p.position_at(.5) - origin).length
                                       for (_, p), origin in zip(current.linked_edges, endpoints, strict=True)), 1.e-3)

    def test_cached_inclined_circles_cannot_enter_new_plane_when_source_is_lost(self):
        graph, _, _, receiving, support, recipe, geometry = setup('torus')
        graph.set_parameters({'shift': '.2 mm'})
        names = {name for name, _ in geometry.edges}
        self.assertEqual(lost_projections(graph, receiving.id)[0].identifier, recipe['id'])
        current = graph.results[receiving.id]
        self.assertEqual(current.unresolved_section_curves, names)
        self.assertFalse({f'derived:{name}' for name in names} & dict(named_surface_projection_curves(current)).keys())
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        graph.set_parameters({'shift': '0 mm'})
        fixed = redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
        self.assertEqual(fixed.fixed_live_curves, tuple(name for name, _ in geometry.edges))

    def test_tilted_open_conics_review_is_read_only_until_accept(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiving, support, _, geometry = setup('parabola')
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        seen = []
        before = graph.to_data()
        dialog = SketchRedefinePlaneDialog(graph, receiving.id, owner.window, translate=lang.text, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(support.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertTrue(dialog.use_face.isHidden())
        self.assertTrue(dialog.use_later.isHidden())
        self.assertEqual(dialog.plan.fixed_live_curves, tuple(name for name, _ in geometry.edges))
        self.assertIs(seen[-1], dialog.plan)
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        self.assertEqual(graph.to_data(), before)
        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(graph.to_data(), before)
