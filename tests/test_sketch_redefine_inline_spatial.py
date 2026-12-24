"""A plane redefinition moves the sketch's own native 3D geometry rigidly."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, solid=True):
    base = Feature.create('Original sketch plane','datum_plane',{
        'origin':[2.,7.,3.],'normal':[0.,0.,1.],'x_dir':[1.,0.,0.],
    })
    target = Feature.create('Tilted target datum','datum_plane',{
        'origin':[15.,-4.,6.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.],
    })
    parallel = Feature.create('Parallel target datum','datum_plane',{'origin':[2.,7.,-8.]})
    records = [
        {'id':'line-path','kind':'line','points':[[1.,2.,3.],[3.,4.,7.],[1.,8.,2.]]},
        {'id':'arc-path','kind':'arc','points':[[3.,2.,3.],[7.,4.,3.],[3.,4.,6.]]},
        {'id':'spline-path','kind':'fit_spline',SPATIAL_COORDINATE_LINKS:True,
         'points':[['reach',0.,1.],[1.,3.,7.],[4.,5.,9.],[2.,8.,10.]]},
    ]
    params = {'entities':[], 'inline_spatial_curves':records}
    if solid:
        params['points'] = {'c':[0.,0.]}
        params['entities'] = [{'type':'circle','center':'c','radius':2.}]
    sketch = Feature.create('Planar and spatial sketch' if solid else 'Spatial-only sketch','planar_sketch',params,base.id)
    graph = FeatureGraph([base,target,parallel,sketch],{'reach':'0.8 cm'})
    cap = None
    if solid:
        model = graph.results[sketch.id]
        cap = Feature.create('Sketch-driven stock','extrude',{
            'distance':4.,'profile_index':0,'profile_count':1,'profile_key':model.profile_keys[0],
            'profile_witness':sketch_profile_witness(model,0),
        },sketch.id)
        graph = graph.inserting(len(graph.features),[cap])
    return graph,sketch,target,parallel,cap


class RedefineInlineSpatialTest(TestCase):
    def test_tilted_support_moves_lines_arc_spline_and_existing_profiles_together(self):
        graph,sketch,target,_,cap = design()
        original = graph.results[sketch.id]
        frozen = graph.to_data()
        scoped = redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(scoped.moved_inline_curves,('line-path','arc-path','spline-path'))
        self.assertEqual(scoped.graph.feature_step(sketch.id).parameters,sketch.parameters)
        self.assertEqual(graph.to_data(),frozen)
        new = scoped.graph.results[sketch.id]
        self.assertEqual(original.profile_keys,new.profile_keys)
        self.assertEqual(scoped.graph.body_names[cap.id],graph.body_names[cap.id])
        self.assertAlmostEqual(scoped.graph.latest_solid.volume,graph.latest_solid.volume)
        for (before_id,before),(after_id,after) in zip(original.inline_spatial_edges,new.inline_spatial_edges,strict=True):
            self.assertEqual(before_id,after_id)
            self.assertEqual(before.geom_type,after.geom_type)
            samples = (0.,.17,.43,.78,1.)
            points = [tuple(original.plane.to_local_coords(before.position_at(t))) for t in samples]
            moved = [tuple(new.plane.to_local_coords(after.position_at(t))) for t in samples]
            np.testing.assert_allclose(moved,points,rtol=0.,atol=2.e-7)
        self.assertAlmostEqual((scoped.graph.latest_solid.center() -
            new.plane.from_local_coords(original.plane.to_local_coords(graph.latest_solid.center()))).length,0.,places=8)
        with TemporaryDirectory() as folder:
            path = Path(folder,'Tilted spatial sketch.fcad')
            save_snapshot(path,scoped.graph.latest_solid,[],[],feature_graph=scoped.graph)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        reopened.set_parameters({'reach':'1.3 cm'})
        spline = dict(reopened.results[sketch.id].inline_spatial_edges)['inline3d:spline-path:0']
        coords = tuple(reopened.results[sketch.id].plane.to_local_coords(spline.position_at(0.)))
        np.testing.assert_allclose(coords,[13.,0.,1.],atol=2.e-7)
        self.assertAlmostEqual(reopened.latest_solid.volume,graph.latest_solid.volume)

    def test_spatial_only_sketch_moves_but_existing_external_include_is_not_silently_transformed(self):
        graph,sketch,_,parallel,_ = design(solid=False)
        self.assertEqual([choice.identifier for choice in compatible_redefine_planes(graph,sketch.id)],[parallel.id])
        scoped = redefine_sketch_plane(graph,sketch.id,parallel.id)
        self.assertFalse(scoped.extrusions)
        self.assertFalse(scoped.graph.results[sketch.id].profiles)
        folded = scoped.graph.results[sketch.id]
        delta = np.asarray(scoped.shift)
        before = np.asarray(graph.results[sketch.id].inline_spatial_points)
        np.testing.assert_allclose(np.asarray(folded.inline_spatial_points),before+delta,atol=2.e-7)
        source = Feature.create('Earlier straight 3D path','spatial_sketch',{
            'curve':'line','points':[[0.,0.,8.],[5.,0.,10.]],
        })
        with_external = graph.inserting(3,[source])
        link,_ = make_sketch_link('include','sketch_curve',source.id,with_external.results[source.id],0,None,
                                  graph.results[sketch.id].plane)
        with_external.edit(sketch.id,parameters={**sketch.parameters,'links':[link]})
        baseline = with_external.to_data()
        with self.assertRaisesRegex(ValueError,'included'):
            redefine_sketch_plane(with_external,sketch.id,parallel.id)
        self.assertEqual(with_external.to_data(),baseline)

    def test_native_preview_names_moved_curves_and_cancel_leaves_source_untouched(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,target,_,_ = design()
        window = QtWidgets.QWidget()
        owner = type('Host',(),{'window':window})()
        lang = ShellLanguage(owner)
        lang.locale = 'Russian'
        previews = []
        dialog = SketchRedefinePlaneDialog(graph,sketch.id,window,preview=previews.append,translate=lang.text)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(window.deleteLater)
        before = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn('встроенные 3D-кривые: 3',dialog.review_label.text())
        self.assertIs(previews[-1],dialog.plan)
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(),before)

    def test_tilted_redefinition_carries_a_sweep_with_its_own_profile_and_inline_path(self):
        graph,sketch,target,_,_ = design(solid=False)
        graph.edit(sketch.id,parameters={
            'points':{'c':[0.,0.]},'entities':[{'type':'circle','center':'c','radius':2.}],
            'inline_spatial_curves':[{'id':'upright','kind':'line',
                                      'points':[[0.,0.,0.],[0.,0.,'reach']],
                                      SPATIAL_COORDINATE_LINKS:True}],
        })
        profile = graph.results[sketch.id]
        path = [[sketch.id,'inline3d:upright:0']]
        sweep = Feature.create('Profile and path travel together','sweep',{
            'profile_index':0,'profile_count':1,'profile_key':profile.profile_keys[0],
            'profile_witness':sketch_profile_witness(profile,0),'path':path,
            'fraction':.75,'operation':'new_body',
        },sketch.id)
        graph = graph.inserting(len(graph.features),[sweep])
        plan = redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(plan.sweeps,(sweep.name,))
        self.assertFalse(plan.extrusions)
        self.assertEqual(plan.graph.feature_step(sweep.id),sweep)
        self.assertEqual(plan.graph.body_names[sweep.id],graph.body_names[sweep.id])
        self.assertAlmostEqual(plan.graph.latest_solid.volume,24.*np.pi)
        expected = plan.graph.results[sketch.id].plane.from_local_coords((0.,0.,3.))
        np.testing.assert_allclose(tuple(plan.graph.latest_solid.center()),tuple(expected),atol=2.e-7)
        plan.graph.set_parameters({'reach':'1.2 cm'})
        self.assertAlmostEqual(plan.graph.latest_solid.volume,36.*np.pi)

    def test_sweep_on_a_separate_even_coincident_path_stays_outside_redefine_scope(self):
        graph,sketch,target,_,_ = design(solid=False)
        graph.edit(sketch.id,parameters={'points':{'c':[0.,0.]},
                                         'entities':[{'type':'circle','center':'c','radius':2.}]})
        path = Feature.create('Independent stationary guide','spatial_sketch',{
            'curve':'line','points':[[2.,7.,3.],[2.,7.,10.]],
        })
        graph = graph.inserting(3,[path])
        sketch_data = graph.results[sketch.id]
        guide_id = projectable_sketch_curves(graph.results[path.id])[0][0]
        sweep = Feature.create('Separate path consumer','sweep',{
            'profile_index':0,'profile_count':1,'profile_key':sketch_data.profile_keys[0],
            'path':[[path.id,guide_id]],'operation':'new_body',
        },sketch.id)
        graph = graph.inserting(len(graph.features),[sweep])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError,'embedded 3D path'):
            redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),before)
