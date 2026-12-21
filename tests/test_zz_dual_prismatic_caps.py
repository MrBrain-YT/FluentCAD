"""Both prismatic ends can be replaced without silently closing through holes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_tilted_prismatic_cap import stock_with_hole, upper_cap
from UI.model.dual_prismatic_caps import DUAL_CAP_REPLACEMENT, DUAL_CAP_REPLACEMENT_VERSION, replace_both_prismatic_caps
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tilted_prismatic_cap import TILTED_CAP_REPLACEMENT


def lowered(body):
    return min(body.faces(), key=lambda face:face.center().Z)


def planes():
    return (cad.Plane(origin=(0.,0.,-1.), z_dir=(0.,-.1,1.)),
            cad.Plane(origin=(0.,0.,8.), z_dir=(-.2,0.,1.)))


def steps():
    base = _frozen(stock_with_hole(), cad.Solid.make_box(2.,2.,2.).translate((40.,0.,0.)))
    lower = Feature.create('Lower', 'datum_plane', {'origin':[0.,0.,-1.], 'normal':[0.,-.1,1.], 'x_dir':[1.,0.,0.]})
    upper = Feature.create('Upper', 'datum_plane', {'origin':[0.,0.,'capheight'], 'normal':[-.2,0.,1.], 'x_dir':[0.,1.,0.]})
    return base, lower, upper


class DualCapGeometryTest(unittest.TestCase):
    def test_exact_volume_and_native_rim_for_two_independent_planes(self):
        body = stock_with_hole()
        original = _brep(body)
        bottom, top = planes()
        tasks = [(upper_cap(body), top, True), (lowered(body), bottom, True)]
        changed = replace_both_prismatic_caps(body, tasks)
        reversed_order = replace_both_prismatic_caps(body, list(reversed(tasks)))
        for result in (changed, reversed_order):
            self.assertAlmostEqual(result.volume, 20.*16.*9.-math.pi*4.*9.5, places=6)
            self.assertAlmostEqual(result.bounding_box().min.Z, -1.8)
            self.assertAlmostEqual(result.bounding_box().max.Z, 10.)
            self.assertEqual(len(result.faces()), len(body.faces()))
            hole, = [f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]
            self.assertAlmostEqual(hole.radius, 2.)
            caps = [f for f in result.faces() if f.geom_type == cad.GeomType.PLANE and f.inner_wires()]
            self.assertEqual(len(caps), 2)
            self.assertFalse(result.is_inside((3.,1.,4.)))
        self.assertEqual(_brep(body), original)

    def test_finite_coverage_and_crossing_check_use_full_material_section(self):
        body = stock_with_hole()
        low, high = lowered(body), upper_cap(body)
        bottom, top = planes()
        tiny = cad.Face.make_rect(4.,4.,top)
        full = cad.Face.make_rect(40.,40.,bottom)
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_both_prismatic_caps(body, [(low,full,False),(high,tiny,False)])
        result = replace_both_prismatic_caps(body, [(low,full,False),(high,tiny,True)])
        self.assertTrue(result.is_valid)
        # Centroid remains positive but one outside edge has crossed the lower cap.
        with self.assertRaisesRegex(ValueError, 'intersect'):
            replace_both_prismatic_caps(body, [(low,bottom,False),
                (high,cad.Plane(origin=(0.,0.,.1), z_dir=(-.2,0.,1.)),True)])
        with self.assertRaises(ValueError):
            replace_both_prismatic_caps(body, [(low,bottom,True),(low,top,True)])

    def test_two_parallel_targets_work_and_same_planes_are_a_noop(self):
        body = stock_with_hole()
        lo, hi = lowered(body), upper_cap(body)
        result = replace_both_prismatic_caps(body, [(lo,cad.Plane(origin=(0.,0.,-2.)),True),
                                                    (hi,cad.Plane(origin=(0.,0.,7.)),True)])
        self.assertAlmostEqual(result.volume, (20.*16.-4.*math.pi)*9., places=6)
        with self.assertRaisesRegex(ValueError, 'change a cap'):
            replace_both_prismatic_caps(body, [(lo,cad.Plane(lo),True),(hi,cad.Plane(hi),True)])

    def test_graph_replays_both_planes_and_preserves_named_body_order(self):
        base, lower, upper = steps()
        prefix = FeatureGraph([base, lower, upper], {'capheight':8.})
        stock, source = prefix.latest_solid.solids()[0], prefix.latest_solid
        names = prefix.body_names[base.id]
        pairs = []
        for face, tool in ((upper_cap(stock),upper),(lowered(stock),lower)):
            i, = (i for i,f in enumerate(source.faces()) if face.is_same(f))
            ref = make_reference(base.id, source, 'face', i, names, body_frame=True)
            ref['track_survivors'] = False
            pairs.append({'target_faces':[ref], 'replacement':{'kind':'plane','feature_id':tool.id},
                          'extend_replacement':True, TILTED_CAP_REPLACEMENT:True})
        step = Feature.create('Two reviewed caps', 'replace_face', {'replacement_sets':pairs, DUAL_CAP_REPLACEMENT:True}, base.id)
        self.assertEqual(feature_dependencies(step), {base.id, lower.id, upper.id})
        graph = prefix.inserting(3, [step])
        self.assertEqual(graph.body_names[step.id], names)
        self.assertTrue(graph.latest_solid.solids()[1].is_same(source.solids()[1]))
        graph.set_parameters({'capheight':9.})
        self.assertAlmostEqual(graph.latest_solid.solids()[0].volume, 20.*16.*10.-math.pi*4.*10.5, places=6)
        with TemporaryDirectory() as work:
            path = Path(work)/'Dual caps.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], DUAL_CAP_REPLACEMENT_VERSION)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.body_names[step.id], names)
            self.assertIn(step.id, restored.with_suppression([lower.id], True).blocked)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'dual prismatic cap replacement'):
                load_snapshot(path, include_feature_graph=True)


class DualCapViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_add_second_cap_from_viewport_and_apply_one_undoable_step(self):
        base, lower, upper = steps()
        graph = FeatureGraph([base,lower,upper], {'capheight':8.})
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        source = manager.current_part
        body = source.solids()[0]
        lo, hi = (next(i for i,f in enumerate(source.faces()) if f.is_same(cap))
                  for cap in (lowered(body),upper_cap(body)))
        manager.selected_face_ids = {hi}
        manager.selected_face_id = hi
        panel = owner.open_face_edit('replace_face')
        self.addCleanup(self.close_owned, panel)
        panel.replacement.setCurrentIndex(panel.replacement.findData({'kind':'plane','feature_id':upper.id}))
        panel.prismatic.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        panel.set_list.add_button.click()
        self.assertFalse(panel.ok.isEnabled())
        with patch.object(manager, '_get_face_under_mouse', return_value=(lo,None)):
            panel.scene_click()
        panel.replacement.setCurrentIndex(panel.replacement.findData({'kind':'plane','feature_id':lower.id}))
        panel.prismatic.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIn(DUAL_CAP_REPLACEMENT, panel.parameters())
        self.assertIs(manager.current_part, source)
        panel.ok.click()
        feature = manager.parametric_graph.features[-1]
        editor = owner.open_face_edit('replace_face', editing=feature)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertTrue(editor.prismatic.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
