"""A circular Pipe moves with an embedded path and keeps its chosen direction."""
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from dataclasses import replace
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_pipe import EMBEDDED_PIPE_ARCHIVE, EMBEDDED_PIPE_PATH
from UI.model.snapshot import load_snapshot,save_snapshot


def design():
    old = Feature.create('Flat stock frame','datum_plane',{'origin':[0.,-2.,7.]})
    new = Feature.create('Tilted stock frame','datum_plane',{
        'origin':[12.,1.,-3.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.],
    })
    path = Feature.create('Embedded tube centerline','planar_sketch',{'entities':[],'inline_spatial_curves':[
        {'id':'line','kind':'line',SPATIAL_COORDINATE_LINKS:True,'points':[[0.,0.,0.],[0.,0.,'length']]},
    ]},old.id)
    pipe = Feature.create('Formed tube','pipe',{
        'path':[[path.id,'inline3d:line:0']],EMBEDDED_PIPE_PATH:True,'size':4.,'thickness':.5,'percent':'coverage','reverse':True,
    },path.id)
    return FeatureGraph([old,new,path,pipe],{'length':'2 cm','coverage':60.}),path,new,pipe


class RedefineInlinePipeTest(TestCase):
    def test_reverse_fractional_hollow_pipe_moves_and_keeps_live_dimensions(self):
        graph,path,target,pipe = design()
        prior = graph.to_data()
        before = graph.latest_solid
        plan = redefine_sketch_plane(graph,path.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),prior)
        self.assertEqual(plan.pipes,(pipe.name,))
        self.assertEqual(plan.rigid_consumer_ids,(pipe.id,))
        self.assertEqual(plan.graph.feature_step(pipe.id),pipe)
        after = plan.graph.latest_solid
        self.assertEqual(plan.graph.body_names[pipe.id],graph.body_names[pipe.id])
        self.assertAlmostEqual(after.volume,21.*pi,places=7)
        self.assertAlmostEqual(after.volume,before.volume,places=7)
        new_plane = plan.graph.results[path.id].plane
        np.testing.assert_allclose(tuple(after.center()),tuple(new_plane.from_local_coords((0.,0.,14.))),atol=2.e-7)
        with TemporaryDirectory() as root:
            filename = Path(root,'Hollow moved tube.fcad')
            save_snapshot(filename,after,[],[],feature_graph=plan.graph)
            with ZipFile(filename) as archive:
                contents = {entry:archive.read(entry) for entry in archive.namelist()}
            manifest = json.loads(contents['manifest.json'])
            self.assertEqual(manifest['version'],EMBEDDED_PIPE_ARCHIVE)
            reopened = load_snapshot(filename,include_feature_graph=True)[-1]
            unsupported = filename.with_name('Missing embedded Pipe capability.fcad')
            contents['manifest.json'] = json.dumps({**manifest,'version':EMBEDDED_PIPE_ARCHIVE-1})
            with ZipFile(unsupported,'w') as archive:
                for entry,data in contents.items():
                    archive.writestr(entry,data)
            with self.assertRaisesRegex(ValueError,'archive'):
                load_snapshot(unsupported,include_feature_graph=True)
        reopened.set_parameters({'length':'3 cm','coverage':50.})
        self.assertAlmostEqual(reopened.latest_solid.volume,26.25*pi,places=7)
        np.testing.assert_allclose(tuple(reopened.latest_solid.center()),
                                   tuple(new_plane.from_local_coords((0.,0.,22.5))),atol=2.e-7)

    def test_world_dependent_downstream_body_and_unreviewed_pipe_sections_fail_closed(self):
        graph,path,target,pipe = design()
        square = graph.replacing(replace(pipe,parameters={**pipe.parameters,'section':'square'}))
        before = square.to_data()
        with self.assertRaisesRegex(ValueError,'isolated circular Pipe'):
            redefine_sketch_plane(square,path.id,target.id,allow_reorient=True)
        self.assertEqual(square.to_data(),before)
        name, = graph.body_names[pipe.id]
        move = Feature.create('World-placement dependency','move',{'body_targets':[name],'translation':[3.,0.,0.]},pipe.id)
        dependent = graph.inserting(len(graph.features),[move])
        before = dependent.to_data()
        with self.assertRaisesRegex(ValueError,'isolated circular Pipe'):
            redefine_sketch_plane(dependent,path.id,target.id,allow_reorient=True)
        self.assertEqual(dependent.to_data(),before)

    def test_pipe_picker_offers_the_actual_3d_sketch_path_before_acceptance(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.pipe_dialog import PipeDialog
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,path,_,pipe = design()
        stock = graph.before(pipe.id)
        from UI.model.sketch_pipe import pipe_tangent_expansion
        from UI.model.thin_tangent_chain import candidate_curves
        key = 'inline3d:line:0'
        self.assertNotIn(key,candidate_curves(stock.results[path.id],spatial_sections=True))
        self.assertEqual(pipe_tangent_expansion([[path.id,key]],stock.results,embedded_spatial=True),[[path.id,key]])
        scene = pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(stock,allow_empty=True)
        dialog = PipeDialog(manager)
        self.addCleanup(dialog.deleteLater)
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(path.id))
        dialog.use_chain.click()
        dialog.timer.stop()
        dialog.refresh()
        self.assertEqual(dialog.path,[(path.id,'inline3d:line:0')])
        self.assertIsNotNone(dialog.candidate)
        self.assertTrue(dialog.feature.parameters[EMBEDDED_PIPE_PATH])
        self.assertTrue(dialog.result_shape.is_valid)
        self.assertIs(manager.parametric_graph,stock)
        dialog.reject()
        self.assertIs(manager.parametric_graph,stock)

    def test_legacy_coplanar_inline_path_keeps_its_original_archive_contract(self):
        graph,path,_,pipe = design()
        planar = replace(path,parameters={**path.parameters,'inline_spatial_curves':[
            {'id':'line','kind':'line','points':[[0.,0.,0.],[20.,0.,0.]]},
        ]})
        graph = graph.replacing(planar)
        args = {key:value for key,value in pipe.parameters.items() if key != EMBEDDED_PIPE_PATH}
        legacy = graph.replacing(replace(pipe,parameters=args))
        with TemporaryDirectory() as root:
            filename = Path(root,'Legacy planar inline pipe.fcad')
            save_snapshot(filename,legacy.latest_solid,[],[],feature_graph=legacy)
            with ZipFile(filename) as archive:
                self.assertLess(json.loads(archive.read('manifest.json'))['version'],EMBEDDED_PIPE_ARCHIVE)
            self.assertAlmostEqual(load_snapshot(filename,include_feature_graph=True)[-1].latest_solid.volume,
                                   legacy.latest_solid.volume,places=8)
        with self.assertRaisesRegex(ValueError,'requires a saved native 3D sketch segment'):
            graph.replacing(replace(pipe,parameters={**pipe.parameters,EMBEDDED_PIPE_PATH:False}))
