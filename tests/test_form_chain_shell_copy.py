"""One ordinary open shell keeps the exact native seams of a saved Form route."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import json

from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_ARCHIVE, FORM_CHAIN_SHELL_KIND, chain_shell_route
from UI.model.form_plane_output import _copy_matches
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SewnSurfaceBody
from test_elliptic_spline_projection_links import rewrite_manifest
from test_form_chain_surface import model
from test_planar_patch_surface import _brep


def shell_step(graph, chain):
    return Feature.create('Связанная обычная оболочка', FORM_CHAIN_SHELL_KIND, {
        'source_face_ids': list(graph.results[chain.id].source_ids),
    }, chain.id)


class FormChainShellCopyTest(TestCase):
    def assert_copied(self, graph, chain, output, axis):
        original = graph.results[chain.id]
        copied = graph.results[output.id]
        self.assertIs(type(copied), SewnSurfaceBody)
        self.assertEqual(copied.operation, FORM_CHAIN_SHELL_KIND)
        self.assertEqual(original.source_ids, copied.source_ids)
        self.assertTrue(copied.shell.is_valid)
        self.assertFalse(copied.shell.wrapped.Closed())
        self.assertEqual(len(copied.shell.faces()), len(original.shell.faces()))
        self.assertEqual(len(copied.free_edges), len(original.free_edges))
        self.assertEqual(len(copied.shell.edges()), len(original.shell.edges()))
        self.assertTrue(all(not new.wrapped.IsPartner(old.wrapped)
                            for old in original.shell.edges() for new in copied.shell.edges()))
        sides = []
        for old, new in zip(original.source_faces, copied.source_faces, strict=True):
            self.assertTrue(_copy_matches(old, new))
            self.assertFalse(old.wrapped.IsPartner(new.wrapped))
            old_sides, new_sides = _chart_boundary_edges(old), _chart_boundary_edges(new)
            for key, edge in old_sides.items():
                self.assertAlmostEqual(edge.length, new_sides[key].length, places=9)
                self.assertEqual(BRep_Tool.Tolerance_s(edge.wrapped), BRep_Tool.Tolerance_s(new_sides[key].wrapped))
            sides.append(new_sides)
        for previous, following in zip(sides, sides[1:]):
            seam = previous[axis + '+']
            self.assertTrue(seam.is_same(following[axis + '-']))
            self.assertFalse(any(edge.is_same(seam) for edge in copied.free_edges))
        return copied

    def test_exact_independent_copy_preserves_every_shared_seam_without_resewing(self):
        for axis in ('u', 'v'):
            with self.subTest(axis=axis):
                graph, _, _, _, chain = model(axis)
                original = graph.results[chain.id]
                raw = _brep(original.shell)
                output = shell_step(graph, chain)
                with patch('UI.model.form_bridge_chain._build_shell', side_effect=AssertionError('Do not resew')):
                    candidate = graph.inserting(len(graph.features), [output])
                self.assertEqual(feature_dependencies(output), {chain.id, *original.source_ids})
                self.assertIs(candidate.results[chain.id], original)
                self.assertEqual(_brep(original.shell), raw)
                self.assert_copied(candidate, chain, output, axis)
                self.assertIn(output.id, {identity for _, identity, _, _ in candidate.surface_body_steps()})
                self.assertIsNone(candidate.latest_solid_id)
                with self.assertRaisesRegex(RebuildError, 'already has a linked ordinary shell'):
                    candidate.inserting(len(candidate.features), [shell_step(candidate, chain)])

    def test_save_reopen_and_edit_keep_route_but_shortening_blocks_copy_until_restored(self):
        graph, _, bridges, support, chain = model('v')
        output = shell_step(graph, chain)
        graph = graph.inserting(len(graph.features), [output])
        old = self.assert_copied(graph, chain, output, 'v')
        graph.edit(support.id, parameters={**support.parameters, 'origin': [7., -4., 7.]})
        moved = self.assert_copied(graph, chain, output, 'v')
        self.assertGreater((moved.source_faces[0].center() - old.source_faces[0].center()).length, 1.)
        params = graph.feature_step(chain.id).parameters
        graph.edit(chain.id, parameters={'bridges': [item.id for item in bridges[:-1]]})
        self.assertTrue(graph.results[chain.id].shell.is_valid)
        self.assertNotIn(output.id, graph.results)
        self.assertIn('saved complete chart route', graph.blocked[output.id])
        graph.edit(chain.id, parameters=params)
        self.assertNotIn(output.id, graph.blocked)
        self.assert_copied(graph, chain, output, 'v')
        with TemporaryDirectory() as work:
            fresh, old = (Path(work, name) for name in ('linked-form-shell.fcad', 'older.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], FORM_CHAIN_SHELL_ARCHIVE)
            rewrite_manifest(fresh, old, lambda m: m.update(version=867))
            with self.assertRaisesRegex(ValueError, 'Unsupported Form archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assert_copied(loaded, chain, output, 'v')

    def test_reversed_route_is_not_silently_substituted_and_duplicates_are_invalid(self):
        graph, _, _, _, chain = model('u')
        route = list(graph.results[chain.id].source_ids)
        with self.assertRaisesRegex(ValueError, 'complete ordered set'):
            chain_shell_route({'source_face_ids': route[:-1] + [route[0]]})
        with self.assertRaisesRegex(ValueError, 'complete ordered set'):
            chain_shell_route({'source_face_ids': route[:-1]})
        reversed_output = Feature.create('Неверный порядок', FORM_CHAIN_SHELL_KIND,
                                         {'source_face_ids': route[::-1]}, chain.id)
        draft = graph.inserting(len(graph.features), [reversed_output])
        self.assertIn('saved complete chart route', draft.blocked[reversed_output.id])
        self.assertNotIn(reversed_output.id, draft.results)
        self.assertTrue(draft.results[chain.id].shell.is_valid)
