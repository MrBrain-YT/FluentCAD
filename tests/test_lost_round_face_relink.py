"""Relink disk and annulus face projections without swapping closed boundaries."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as scene_fixture
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_face_relink import (
    ROUND_FACE_RELINK, ROUND_FACE_SUPPORT_ARCHIVE, _round_roles,
    make_reviewed_face_replacement, rebuild_round_face_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def top(shape):
    return max(range(len(shape.faces())),key=lambda index:shape.faces()[index].center().Z)


def cylinder(name, radius, xy=(0.,0.)):
    return Feature.create(name,'primitive',{'type':'cylinder','dimensions':[radius,6.],
                                           'position':[*xy,0.]})


def opening(source, xy):
    return Feature.create('Through opening','primitive',{'type':'cylinder','dimensions':[2.,20.],
                          'position':[*xy,0.],'operation':'cut'},source.id)


def design(*, annulus):
    old_root = cylinder('Old pad', 6.)
    new_root = cylinder('Replacement pad', 'radius', (12.,2.))
    old = opening(old_root,(0.,0.)) if annulus else old_root
    new = opening(new_root,(12.,2.)) if annulus else new_root
    plane = Feature.create('Sketch plane','datum_plane',{})
    sketch = Feature.create('Reference outline','planar_sketch',{'entities':[]},plane.id)
    features = [old_root,old,new_root,new] if annulus else [old,new]
    graph = FeatureGraph([*features,plane,sketch],{'radius':8.})
    shape = graph.results[old.id]
    link,_ = make_sketch_link('project','face',old.id,shape,top(shape),graph.body_names[old.id],
                              cad.Plane.XY,link_id='cap')
    link['anchors'] = list(reversed(link['anchors']))
    graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
    original = graph.results[sketch.id]
    profile = max(range(len(original.profiles)),key=lambda i:original.profiles[i].area)
    consumer = Feature.create('Consumer with exact boundary witness','extrude',{
        'distance':2.,'profile_index':profile,'profile_count':len(original.profiles),
        'profile_key':original.profile_keys[profile],'profile_witness':sketch_profile_witness(original,profile),
    },sketch.id)
    outer = _round_roles(original.linked_edges,original.plane)['outer'][0]
    index = next(i for i,(key,_) in enumerate(projectable_sketch_curves(original)) if key == 'derived:'+outer)
    copied,_ = make_sketch_link('project','sketch_curve',sketch.id,original,index,None,cad.Plane.XY)
    child = Feature.create('Projection of original outer boundary','planar_sketch',{'entities':[],'links':[copied]},plane.id)
    graph = graph.inserting(len(graph.features),[consumer,child])
    graph.edit(old_root.id,parameters={'type':'box','dimensions':[12.,12.,6.]})
    return graph, sketch, new, consumer, child


def replace_face(graph, sketch, new, *, shape=None, index=None):
    target = graph.results[new.id] if shape is None else shape
    original = graph.feature_step(sketch.id).parameters['links'][0]
    return make_reviewed_face_replacement(original,new.id,target,top(target) if index is None else index,
                                          graph.body_names[new.id],graph.results[sketch.id].plane)


class LostRoundFaceRelinkTest(TestCase):
    def test_disk_and_permuted_annulus_relink_through_file_and_parameter_change(self):
        for annulus in (False,True):
            with self.subTest(annulus=annulus):
                graph,sketch,new,consumer,child = design(annulus=annulus)
                lost, = lost_projections(graph,sketch.id)
                self.assertTrue(lost.can_relink)
                raw = graph.to_data()
                old = graph.results[sketch.id]
                ref,preview = replace_face(graph,sketch,new)
                self.assertTrue(ref[ROUND_FACE_RELINK])
                new_graph = relink_lost_projection(graph,sketch.id,lost.identifier,ref,preview)
                self.assertEqual(graph.to_data(),raw)
                rebuilt = new_graph.results[sketch.id]
                self.assertEqual(_round_roles(old.linked_edges,old.plane),_round_roles(rebuilt.linked_edges,rebuilt.plane))
                self.assertCountEqual(old.profile_keys,rebuilt.profile_keys)
                self.assertAlmostEqual(new_graph.results[consumer.id].volume,2*np.pi*(64-(4 if annulus else 0)))
                self.assertAlmostEqual(new_graph.results[child.id].linked_edges[0][1].radius,8.)
                self.assertFalse(new_graph.link_issues)
                with TemporaryDirectory() as directory:
                    output = Path(directory,'Round relink.fcad')
                    save_snapshot(output,new_graph.latest_solid,[],[],feature_graph=new_graph)
                    with ZipFile(output) as archive:
                        payload = {name:archive.read(name) for name in archive.namelist()}
                    manifest = json.loads(payload['manifest.json'])
                    self.assertEqual(manifest['version'],ROUND_FACE_SUPPORT_ARCHIVE)
                    reopened = load_snapshot(output,include_feature_graph=True)[-1]
                    older = output.with_name('Missing round capability.fcad')
                    manifest['version'] = ROUND_FACE_SUPPORT_ARCHIVE-1
                    payload['manifest.json'] = json.dumps(manifest)
                    with ZipFile(older,'w') as archive:
                        for name,data in payload.items():
                            archive.writestr(name,data)
                    with self.assertRaisesRegex(ValueError,'archive'):
                        load_snapshot(older,include_feature_graph=True)
                reopened.set_parameters({'radius':9.})
                self.assertFalse(reopened.link_issues)
                self.assertAlmostEqual(reopened.results[child.id].linked_edges[0][1].radius,9.)
                self.assertAlmostEqual(reopened.results[consumer.id].center().X,12.)

    def test_eccentric_opening_is_relinked_but_disk_and_aliases_fail_closed(self):
        graph,sketch,new,_,_ = design(annulus=True)
        baseline = graph.to_data()
        displaced = cad.Cylinder(8.,6.) - cad.Pos(2.,0.,0.)*cad.Cylinder(2.,16.)
        repaired,preview = replace_face(graph,sketch,new,shape=displaced)
        self.assertTrue(repaired[ROUND_FACE_RELINK])
        edge_by_name = dict(preview.edges)
        roles = _round_roles(preview.edges,cad.Plane.XY)
        self.assertAlmostEqual(edge_by_name[roles['inner'][0]].arc_center.X,2.)
        self.assertAlmostEqual(edge_by_name[roles['outer'][0]].arc_center.X,0.)
        with self.assertRaisesRegex(ValueError,'boundary count'):
            replace_face(graph,sketch,new,shape=cad.Cylinder(8.,6.))
        ref,_ = replace_face(graph,sketch,new)
        forged = {**ref,'anchors':list(reversed(ref['anchors']))}
        with self.assertRaisesRegex(ValueError,'identities'):
            rebuild_round_face_projection(forged,graph.results[new.id],graph.body_names[new.id],cad.Plane.XY)
        forged['anchors'] = [ref['anchors'][0]]*2
        with self.assertRaisesRegex(ValueError,'Invalid managed'):
            rebuild_round_face_projection(forged,graph.results[new.id],graph.body_names[new.id],cad.Plane.XY)
        self.assertEqual(graph.to_data(),baseline)

    def test_pick_real_cap_in_lost_manager_and_undo_as_one_edit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,new,consumer,_ = design(annulus=True)
        manager,hover = scene_fixture.SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self,manager)
        owner.choose_sketch_link_source = lambda *_: new.id
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        before = manager.history_edit_graph.to_data()
        messages = []
        owner.report_status = manager.status_callback = messages.append

        def choose(dialog):
            self.assertEqual(dialog.windowTitle(),'Управление потерянными проекциями')
            self.assertEqual(dialog.relink.text(),'Связать заново…')
            QtCore.QTimer.singleShot(0,lambda:QtTest.QTest.mouseClick(dialog.relink,QtCore.Qt.LeftButton))
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertTrue(owner.manage_lost_projections('cap'))
        hover(15,2)
        self.assertEqual(len(manager.sketch_modifier.preview_actors),2)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertTrue(manager.stop_sketch_modifier())

        self.assertTrue(owner.manage_lost_projections('cap'))
        hover(15,2)
        manager._on_click()
        self.assertIsNone(manager.sketch_modifier)
        self.assertTrue(messages)
        self.assertAlmostEqual(manager.history_edit_graph.results[consumer.id].center().X,12.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertFalse(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertFalse(manager.history_edit_graph.link_issues)
