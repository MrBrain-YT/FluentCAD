"""Both native curved mouth loops on one exterior face remain independently reviewed."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.face_edit_feature import HEAL_THROUGH_OPENINGS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_native_through import (
    HEAL_CURVED_THROUGH, HEAL_CURVED_THROUGH_ARCHIVE, HEAL_NATIVE_THROUGH,
    heal_native_through_passages, review_native_through_passages,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
import test_zz_heal_blind_pockets as viewport_fixture


def cross_drilled_shell(*, angle=0., lift=0.):
    blank = cad.Solid.make_cylinder(10., 14.)
    blind = cad.Solid.make_cylinder(.75, 12., cad.Plane(origin=(-5., 0., 8.), z_dir=(0., 1., 0.)))
    wanted = blank.cut(blind)
    tool = cad.Solid.make_cylinder(1.3, 25., cad.Plane(origin=(2., -12., 5.), z_dir=(0., 1., 0.)))
    tool = tool.rotate(cad.Axis.Z, angle).translate((0., 0., lift))
    return wanted.cut(tool), wanted


def cross_wall(shape):
    result, = [face for face in shape.faces()
               if face.geom_type == cad.GeomType.CYLINDER and abs(face.radius - 1.3) < 1.e-7]
    return result


class CurvedThroughHealTest(unittest.TestCase):
    def test_two_loops_on_one_cylinder_keep_independent_third_blind_opening(self):
        body, expected = cross_drilled_shell()
        for pose in (cad.Location(), cad.Location((16., -8., 21.), (18., -35., 7.))):
            target = body.moved(pose)
            before = _brep(target)
            selected = (cross_wall(target),)
            review = review_native_through_passages(target, selected, curved=True)
            self.assertEqual(len(review.passages), 1)
            a, b = review.passages[0].mouths
            self.assertEqual(a.face, b.face)
            self.assertNotEqual(a.slot, b.slot)
            self.assertEqual(len(review.faces[a.face].inner_wires()), 3)
            result = heal_native_through_passages(target, selected, curved=True)
            other = expected.moved(pose)
            shared = cad.Compound(BRepAlgoAPI_Common(result.wrapped, other.wrapped).Shape())
            self.assertAlmostEqual(shared.volume, other.volume, delta=1.e-8 * other.volume)
            self.assertAlmostEqual(result.volume, other.volume, delta=1.e-8 * other.volume)
            self.assertEqual(sum(len(face.inner_wires()) for face in result.faces()), 1)
            self.assertEqual(_brep(target), before)

    def test_curved_opt_in_does_not_close_incomplete_or_seam_integrated_perimeters(self):
        body, _ = cross_drilled_shell()
        with self.assertRaisesRegex(ValueError, 'complete mouths'):
            heal_native_through_passages(body, (cross_wall(body),))
        blank = cad.Solid.make_cylinder(10., 14.)
        # This bore crosses the original periodic exterior seam at X+.
        cutter = cad.Solid.make_cylinder(1.3, 24., cad.Plane(origin=(-12., 0., 5.), z_dir=(1., 0., 0.)))
        open_seam = blank.cut(cutter)
        with self.assertRaisesRegex(ValueError, 'complete inner loop'):
            heal_native_through_passages(open_seam, (cross_wall(open_seam),), curved=True)

    def test_exact_archive_replays_curved_loops_without_touching_sibling_solid(self):
        body, expected = cross_drilled_shell()
        sibling = cad.Solid.make_box(4., 5., 6., cad.Plane(origin=(40., 0., 0.)))
        root = _frozen(body, sibling)
        graph = FeatureGraph([root])
        stock = graph.latest_solid
        index = stock.faces().index(cross_wall(stock))
        ref = make_reference(root.id, stock, 'face', index, graph.body_names[root.id], body_frame=True)
        args = {'target_faces': [{**ref, 'track_survivors': False}], HEAL_THROUGH_OPENINGS: True,
                HEAL_NATIVE_THROUGH: True, HEAL_CURVED_THROUGH: True}
        step = Feature.create('Heal exact curved mouths', 'delete_face_heal', args, root.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertTrue(built.latest_solid.solids()[-1].is_same(stock.solids()[-1]))
        self.assertAlmostEqual(built.latest_solid.volume, expected.volume + sibling.volume, places=6)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'curved-passages.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], HEAL_CURVED_THROUGH_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertAlmostEqual(loaded.latest_solid.volume, built.latest_solid.volume)
            m['version'] = 428
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'curved through-passage Heal archive'):
                load_snapshot(file)


class CurvedThroughHealViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_heal_panel_requires_curve_opt_in_then_previews_before_one_undo(self):
        body, wanted = cross_drilled_shell()
        root = _frozen(body)
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        index = manager.current_part.faces().index(cross_wall(manager.current_part))
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        owner.command_actions['delete_face_heal'].trigger()
        panel = owner.active_operation_dialog
        self.addCleanup(self.close_owned, panel)
        self.assertTrue(panel.heal_curved_through.isHidden())
        panel.heal_openings.setChecked(True)
        panel.heal_native_through.setChecked(True)
        self.assertFalse(panel.heal_curved_through.isHidden())
        self.assertFalse(panel.ok.isEnabled())
        panel.heal_curved_through.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[HEAL_CURVED_THROUGH])
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, wanted.volume)
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.heal_curved_through.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
