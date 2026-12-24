"""Explicitly relink a perforated cap without guessing which opening is which."""
from math import pi
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_face_relink import (
    ROUND_FACE_MULTI_ARCHIVE, _round_roles, make_reviewed_face_replacement, rebuild_round_face_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_lost_round_face_relink import top


def cap(name, x, size, holes):
    root = Feature.create(name,'primitive',{'type':'cylinder','dimensions':[size,5.],'position':[x,0.,0.]})
    features = [root]
    for i,(dx,y,radius) in enumerate(holes,1):
        features.append(Feature.create(f'{name} opening {i}','primitive',{
            'type':'cylinder','dimensions':[radius,15.],
            'position':[f'{x}+({dx})' if isinstance(x,str) else x+dx,y,0.],'operation':'cut',
        },features[-1].id))
    return features


def design():
    source = cap('Before',0.,10.,[(-3.,-3.,1.),(4.,3.,1.2),(-4.,4.,.8)])
    replacement = cap('After','position',12.,[(-4.,5.,1.4),(5.,2.,1.7),(-4.,-3.,1.1)])
    plane = Feature.create('XY','datum_plane',{})
    sketch = Feature.create('Three hole contour','planar_sketch',{'entities':[]},plane.id)
    graph = FeatureGraph([*source,*replacement,plane,sketch],{'position':25.})
    original = graph.results[source[-1].id]
    linked,_ = make_sketch_link('project','face',source[-1].id,original,top(original),
                                 graph.body_names[source[-1].id],cad.Plane.XY,link_id='four-boundaries')
    linked['anchors'] = [linked['anchors'][i] for i in (3,0,2,1)]
    graph.edit(sketch.id,parameters={'entities':[],'links':[linked]})
    result = graph.results[sketch.id]
    profile = next(i for i,face in enumerate(result.profiles) if len(face.inner_wires()) == 3)
    extrude = Feature.create('Perforated boss','extrude',{
        'distance':2.,'profile_index':profile,'profile_key':result.profile_keys[profile],
        'profile_count':len(result.profiles),'profile_witness':sketch_profile_witness(result,profile),
    },sketch.id)
    graph = graph.inserting(len(graph.features),[extrude])
    graph.edit(source[0].id,parameters={'type':'box','dimensions':[20.,20.,5.]})
    return graph,sketch,replacement[-1],extrude


class MultipleHoleFaceRelinkTest(TestCase):
    def test_lost_face_with_three_distinct_holes_relinks_without_permuting_old_contours(self):
        graph,sketch,new,extrude = design()
        lost, = lost_projections(graph,sketch.id)
        self.assertTrue(lost.can_relink)
        frozen = graph.to_data()
        old = graph.results[sketch.id]
        original = graph.feature_step(sketch.id).parameters['links'][0]
        shape = graph.results[new.id]
        link,preview = make_reviewed_face_replacement(original,new.id,shape,top(shape),
                                                      graph.body_names[new.id],old.plane)
        candidate = relink_lost_projection(graph,sketch.id,lost.identifier,link,preview)
        self.assertEqual(graph.to_data(),frozen)
        restored = candidate.results[sketch.id]
        self.assertEqual(_round_roles(restored.linked_edges,restored.plane),_round_roles(old.linked_edges,old.plane))
        self.assertCountEqual(restored.profile_keys,old.profile_keys)
        radii = dict(restored.linked_edges)
        roles = _round_roles(restored.linked_edges,restored.plane)
        self.assertAlmostEqual(radii[roles[('left','bottom')][0]].radius,1.1)
        self.assertAlmostEqual(radii[roles[('left','top')][0]].radius,1.4)
        self.assertAlmostEqual(radii[roles[('right','top')][0]].radius,1.7)
        self.assertAlmostEqual(candidate.results[extrude.id].volume,2*pi*(144-1.1**2-1.4**2-1.7**2))
        # A forged binding that points one labelled hole at a different
        # actually existing hole is rejected rather than repaired implicitly.
        ids = [int(roles[key][0].rsplit(':',1)[1]) for key in [('left','top'),('right','top')]]
        anchors = link['anchors'][:]
        anchors[ids[0]],anchors[ids[1]] = anchors[ids[1]],anchors[ids[0]]
        with self.assertRaisesRegex(ValueError,'boundary identities'):
            rebuild_round_face_projection({**link,'anchors':anchors},shape,graph.body_names[new.id],old.plane)
        with TemporaryDirectory() as folder:
            path = Path(folder,'Perforated cap.fcad')
            save_snapshot(path,candidate.latest_solid,[],[],feature_graph=candidate)
            with ZipFile(path) as archive:
                entries = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'],ROUND_FACE_MULTI_ARCHIVE)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
            downgraded = path.with_name('Missing multi-boundary capability.fcad')
            entries['manifest.json'] = json.dumps({**manifest,'version':ROUND_FACE_MULTI_ARCHIVE-1})
            with ZipFile(downgraded,'w') as archive:
                for name,data in entries.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'archive'):
                load_snapshot(downgraded,include_feature_graph=True)
        loaded.set_parameters({'position':32.})
        self.assertFalse(loaded.link_issues)
        moved = loaded.results[sketch.id]
        self.assertEqual(_round_roles(moved.linked_edges,moved.plane),roles)
        self.assertAlmostEqual(loaded.results[extrude.id].center().X - candidate.results[extrude.id].center().X,7.)

    def test_ambiguous_quadrants_and_overlapping_holes_are_refused_even_inside_the_outer_wire(self):
        def circle(center, radius):
            return cad.Edge.make_circle(radius,cad.Plane((*center,0.)))

        outer = circle((0.,0.),12.)
        cases = [
            (circle((3.,3.),1.),circle((7.,5.),1.),'separate quadrants'),
            (circle((0.,3.),1.),circle((-6.,-4.),1.),'separate quadrants'),
            (circle((-1.,1.),2.),circle((1.,1.),2.),'separate and must not contain'),
        ]
        for a,b,error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError,error):
                _round_roles([('b',b),('outer',outer),('a',a)],cad.Plane.XY)

    def test_native_pick_previews_each_hole_and_commit_undo_preserve_the_lost_workflow(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        import test_independent_sketch_projection as projection_fixture
        import test_sketch_scene_constraints as scene_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,new,extrude = design()
        manager,hover = scene_fixture.SketchSceneConstraintsTest.viewport(self,sketch,graph)
        scene = manager.plotter
        scene.camera_position = [(25.,0.,55.),(25.,0.,0.),(0.,1.,0.)]
        scene.camera.parallel_scale = 14.
        scene.reset_camera_clipping_range()
        scene.render()
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self,manager)
        owner.choose_sketch_link_source = lambda *_:new.id
        prior = graph.to_data()

        def choose(dialog):
            QtCore.QTimer.singleShot(0,lambda:QtTest.QTest.mouseClick(dialog.relink,QtCore.Qt.LeftButton))
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertTrue(owner.manage_lost_projections('four-boundaries'))
        hover(25.,0.)
        self.assertEqual(len(manager.sketch_modifier.preview_actors),4)
        self.assertEqual(manager.history_edit_graph.to_data(),prior)
        manager._on_click()
        self.assertIsNone(manager.sketch_modifier)
        rebuilt = manager.history_edit_graph
        self.assertFalse(rebuilt.link_issues)
        self.assertAlmostEqual(rebuilt.results[extrude.id].volume,2*pi*(144-1.1**2-1.4**2-1.7**2))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),prior)
        self.assertFalse(manager.undo_solid())
