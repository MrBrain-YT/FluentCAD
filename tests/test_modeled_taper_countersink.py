"""Finite countersunk nominal modeled NPT, with a conical mouth and plain pilot."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.modeled_taper_pipe_thread import MODELED_TAPER_SINK_ARCHIVE, modeled_taper_thread_tool
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import hole_at_face_center
from UI.model.taper_pipe_threads import NPT_THREADS, countersink_taper_depth, taper_thread_tool
from test_hole_taper_tap import top, select
from test_sheet_base_flange import archive_version


class ModeledTaperCountersinkTest(unittest.TestCase):
    def test_native_mouth_helix_and_pilot_remain_distinct_at_an_oblique_datum(self):
        thread = NPT_THREADS['1/8']
        length, depth, diameter, angle = 5., 9., 11., 90.
        datum = cad.Plane((3., -4., 7.), z_dir=(.3, .4, 1.))
        start = countersink_taper_depth(thread, length, diameter, angle)
        ordinary = taper_thread_tool(thread, datum, depth, length, head_diameter=diameter, head_angle=angle)
        for left in (False, True):
            with self.subTest(left=left):
                tool = modeled_taper_thread_tool(thread, datum, depth, length, left=left,
                                                head_diameter=diameter, head_angle=angle)
                self.assertTrue(tool.is_valid)
                self.assertGreater(tool.volume, ordinary.volume)
                def sample(z, theta, radius):
                    p = datum.origin + datum.z_dir*z + (datum.x_dir*math.cos(theta)+datum.y_dir*math.sin(theta))*radius
                    return tool.is_inside(p)
                angles = [math.tau*i/32 for i in range(32)]
                for z in (.1*start, .5*start, .9*start):
                    r = diameter/2.-z*math.tan(math.radians(angle/2.))
                    self.assertTrue(all(sample(z, a, r-.01) for a in angles))
                    self.assertFalse(any(sample(z, a, r+.01) for a in angles))
                z = start + .4*thread.pitch
                def groove(station):
                    r = thread.minor_radius(station)+.45*thread.basic_thread_depth
                    return [sample(station, a, r) for a in angles]
                first, second = groove(z), groove(z+.25*thread.pitch)
                self.assertIn(True, first)
                self.assertIn(False, first)
                shift = -8 if left else 8
                self.assertGreater(sum(a==b for a,b in zip(second, [first[(i-shift)%32] for i in range(32)]))/32,.86)
                self.assertTrue(all(sample(length+1., a, thread.minor_radius(length)-.01) for a in angles))
                self.assertFalse(any(sample(length+1., a, thread.minor_radius(length)+.01) for a in angles))

    def test_two_full_turns_below_mouth_are_required_before_native_sweep(self):
        thread = NPT_THREADS['1/8']
        length = 3.*thread.pitch
        # A plain nominal tap can leave one turn below the countersink;
        # modeled mode needs two, independently of total hole depth.
        head_depth = 1.5*thread.pitch
        diameter = 2.*(thread.minor_radius()+head_depth*(1.-1./32.))
        self.assertTrue(taper_thread_tool(thread, cad.Plane.XY, 8., length,
                                        head_diameter=diameter, head_angle=90.).is_valid)
        with self.assertRaisesRegex(ValueError, 'two full turns'):
            modeled_taper_thread_tool(thread, cad.Plane.XY, 8., length,
                                      head_diameter=diameter, head_angle=90.)

    def test_native_hole_and_graph_archive_retain_countersink(self):
        stock = Feature.create('Stock', 'primitive', {'type':'box','dimensions':[35.,35.,20.]})
        graph = FeatureGraph([stock])
        index = top(graph.latest_solid)
        ref = make_reference(stock.id,graph.latest_solid,'face',index,graph.body_names[stock.id],body_frame=True)
        args = {'hole_kind':'countersink','head_diameter':10.,'head_angle':90.,'taper_tap':select('1/8'),
                'taper_length':3.5,'depth':8.}
        plain = hole_at_face_center(graph.latest_solid,index,0.,8.,kind='countersink',**{k:v for k,v in args.items() if k not in ('depth','hole_kind')})
        hole = Feature.create('Modeled countersink','hole',{'face':ref,**args,'modeled_taper':True},stock.id)
        built = graph.inserting(1,[hole])
        self.assertTrue(built.latest_solid.is_valid)
        self.assertLess(built.latest_solid.volume,plain.volume)
        self.assertNotIn(hole.id,built.drilled_threads)
        with TemporaryDirectory() as loc:
            path=Path(loc,'countersink.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),MODELED_TAPER_SINK_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            downgraded = Path(loc, 'invalid-old-version.fcad')
            with zipfile.ZipFile(path) as source, zipfile.ZipFile(downgraded, 'w') as destination:
                for name in source.namelist():
                    content = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(content)
                        manifest['version'] = MODELED_TAPER_SINK_ARCHIVE-1
                        content = json.dumps(manifest).encode()
                    destination.writestr(name,content)
            with self.assertRaisesRegex(ValueError, 'modeled NPT countersink archive'):
                load_snapshot(downgraded,include_feature_graph=True)
        self.assertAlmostEqual(loaded.latest_solid.volume,built.latest_solid.volume,places=5)
        self.assertEqual(loaded.features[-1].parameters['hole_kind'],'countersink')
        self.assertTrue(loaded.features[-1].parameters['modeled_taper'])
        loaded.edit(hole.id,parameters={'face':ref,**args})
        self.assertAlmostEqual(loaded.latest_solid.volume,plain.volume,places=5)

    def test_hole_panel_can_commit_and_reopen_modeled_countersink(self):
        from unittest.mock import Mock
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        stock=Feature.create('Stock','primitive',{'type':'box','dimensions':[35.,35.,20.]})
        graph=FeatureGraph([stock])
        manager.install_parametric_graph(graph,reset_history=True)
        shape=manager.current_part
        dialog=fixture.open_hole()
        self.addCleanup(dispose_viewport_test_widget,dialog)
        c=dialog.controls
        manager._get_face_under_mouse=Mock(return_value=(top(shape),None))
        manager.cell_picker=Mock()
        manager.cell_picker.GetPickPosition.return_value=(0.,0.,10.)
        manager._on_click()
        for key, value in (('hole_tap_type','taper'),('hole_kind','countersink')):
            c[key].setCurrentIndex(c[key].findData(value))
        c['head_diameter'].setValue(10.)
        c['head_angle'].setValue(90.)
        c['depth'].setValue(8.)
        c['custom_taper_length'].setChecked(True)
        c['taper_length'].setValue(3.5)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        plain=dialog.result_shape.volume
        c['modeled_taper'].setChecked(True)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertLess(dialog.result_shape.volume,plain)
        self.assertIs(manager.parametric_graph,graph)
        dialog.accept()
        hole=manager.parametric_graph.features[-1]
        self.assertEqual(hole.parameters['hole_kind'],'countersink')
        self.assertTrue(hole.parameters['modeled_taper'])
        owner.edit_feature_settings(hole)
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.fields[('modeled_taper',)][0].isChecked())
        editor.fields[('modeled_taper',)][0].setChecked(False)
        editor.accept()
        self.assertAlmostEqual(manager.current_part.volume,plain,places=5)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.parametric_graph.features[-1].parameters['modeled_taper'])
