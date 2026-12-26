"""Model-space Include edges stay fixed when their receiving root sketch moves."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from test_sketch_brep_open_blend_families import conic_arc, open_spline, prism
from test_sketch_exact_orthographic import at_fraction
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, conic=False):
    if conic:
        edge = conic_arc(cad.GeomType.CIRCLE,cad.Plane(origin=(2.,-3.,1.)))
    else:
        edge = open_spline((1.,.8,1.3,1.))
    stock = _frozen(prism(edge))
    move = Feature.create('Position original B-rep','move',{'translation':[0.,0.,0.]},stock.id)
    target = Feature.create('Earlier tilted receiving datum','datum_plane',{
        'origin':[4.,-3.,8.], 'normal':[.2,.8,1.], 'x_dir':[1.,-.25,0.],
    })
    conflict = Feature.create('Earlier datum exactly on source edge','datum_plane',{'origin':[0.,0.,6.]})
    old = Feature.create('Original receiving datum','datum_plane',{})
    root = FeatureGraph([stock,move,target,conflict,old])
    source = root.results[move.id]
    index = next(i for i,e in enumerate(source.edges()) if e.geom_type == edge.geom_type
                 and abs(e.position_at(.5).Z-6.) < 1.e-7)
    link, geometry = make_sketch_link('include','edge',move.id,source,index,root.body_names[move.id],root.results[old.id])
    params = {'points':{'c':[38.,-3.]},'entities':[{'type':'circle','center':'c','radius':2.8}], 'links':[link]}
    sketch = Feature.create('Receiving profile with model edge','planar_sketch',params,old.id)
    graph = root.inserting(len(root.features),[sketch])
    extrude = Feature.create('Independent local extrusion','extrude',{
        'profile_index':0,'profile_key':graph.results[sketch.id].profile_keys[0],
        'distance':4.,'operation':'new_body',
    },sketch.id)
    return graph.inserting(len(graph.features),[extrude]),move,target,conflict,sketch,extrude,geometry.edges[0][0]


class RedefineIncludedBRepTest(TestCase):
    def assert_stationary(self, before, after):
        self.assertEqual(before.geom_type,after.geom_type)
        self.assertEqual(before.is_forward,after.is_forward)
        self.assertEqual(before.is_closed,after.is_closed)
        self.assertAlmostEqual(before.length,after.length,places=7)
        for t in (0.,.17,.41,.69,.83,1.):
            self.assertLess((at_fraction(before,t)-at_fraction(after,t)).length,1.e-7)
        if before.geom_type == cad.GeomType.BEZIER:
            a,b = native_curve(before)[0],native_curve(after)[0]
            self.assertEqual(a.Degree(),b.Degree())
            self.assertEqual([a.Weight(i) for i in range(1,a.NbPoles()+1)],
                             [b.Weight(i) for i in range(1,b.NbPoles()+1)])

    def test_exact_native_included_edge_stationary_and_owned_profile_rebuilds(self):
        for conic in (False,True):
            with self.subTest(conic=conic):
                graph,move,target,_,sketch,extrude,name = design(conic=conic)
                before = graph.to_data()
                original = graph.results[sketch.id]
                edge = dict(original.spatial_edges)[name]
                self.assertIn(name,original.off_plane_edge_names)
                self.assertIn(target.id,{c.identifier for c in compatible_redefine_planes(graph,sketch.id,allow_reorient=True)})
                review = redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
                self.assertEqual(review.fixed_live_curves,(name,))
                changed = review.graph.results[sketch.id]
                self.assertIn(name,changed.off_plane_edge_names)
                self.assert_stationary(edge,dict(changed.spatial_edges)[name])
                self.assertEqual(changed.profile_keys,original.profile_keys)
                self.assertEqual(changed.constraint_status.points.keys(),original.constraint_status.points.keys())
                for key in original.constraint_status.points:
                    np.testing.assert_allclose(changed.constraint_status.points[key],original.constraint_status.points[key],atol=1.e-9)
                self.assertEqual(review.graph.feature_step(extrude.id),graph.feature_step(extrude.id))
                self.assertEqual(review.graph.feature_step(sketch.id).parameters['links'],
                                 graph.feature_step(sketch.id).parameters['links'])
                self.assertEqual(graph.to_data(),before)
                self.assertAlmostEqual(review.graph.latest_solid.volume,graph.latest_solid.volume,places=7)
                with TemporaryDirectory() as work:
                    file = Path(work,'Included edge remains a world reference.fcad')
                    save_snapshot(file,review.graph.latest_solid,[],[],feature_graph=review.graph)
                    opened=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),review.graph.to_data())
                self.assert_stationary(edge,dict(opened.results[sketch.id].spatial_edges)[name])
                delta = (1.,-2.,.5)
                opened.edit(move.id,parameters={'translation':list(delta)})
                self.assert_stationary(edge.translate(delta),dict(opened.results[sketch.id].spatial_edges)[name])

    def test_redefine_refuses_coplanar_uptake_or_cached_only_source(self):
        graph,move,target,conflict,sketch,_,_ = design()
        baseline=graph.to_data()
        with self.assertRaisesRegex(ValueError,'planar profile boundary'):
            redefine_sketch_plane(graph,sketch.id,conflict.id)
        self.assertEqual(graph.to_data(),baseline)
        stock_id=graph.feature_step(move.id).input_id
        stale=FeatureGraph.from_data(baseline)
        stale.edit(stock_id,parameters=_frozen(cad.Box(4.,4.,4.)).parameters)
        self.assertIn(sketch.id,stale.link_issues)
        before=stale.to_data()
        with self.assertRaisesRegex(ValueError,'lost projections'):
            redefine_sketch_plane(stale,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(stale.to_data(),before)

    def test_native_russian_dialog_separates_fixed_include_from_moving_profile(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
        from UI.model.sketch_redefine_plane import compatible_redefine_face_supports

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,target,_,sketch,_,name = design()
        self.assertFalse(compatible_redefine_face_supports(graph,sketch.id,allow_reorient=True))
        before=graph.to_data()
        host=QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language=ShellLanguage(SimpleNamespace(window=host))
        language.locale='Russian'
        previews=[]
        dialog=SketchRedefinePlaneDialog(graph,sketch.id,parent=host,preview=previews.append,translate=language.text)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertIsNotNone(dialog.plan,dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_live_curves,(name,))
        self.assertFalse(dialog.plan.reprojected_links)
        self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
        self.assertIs(previews[-1],dialog.plan)
        self.assertEqual(graph.to_data(),before)
        QtTest.QTest.keyClick(dialog,QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(dialog.result(),QtWidgets.QDialog.Rejected)
        self.assertEqual(graph.to_data(),before)
