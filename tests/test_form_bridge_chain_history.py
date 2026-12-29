"""Linked Form chains preserve source history, version gates and visible aliases."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_ARCHIVE, FORM_BRIDGE_CHAIN_KIND
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_ARCHIVE, FORM_BRIDGE_QUILT_KIND
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.snapshot import load_snapshot,save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_form_bridge_chain import chain_fixture,source_sequence
import test_form_bridge_finish_surface as hosted


def authored_chain(*, axis='u',length=3,tilted=True):
    graph,planes,bridges,support=chain_fixture(axis,length,tilted)
    chain=Feature.create('Открытая цепочка форм',FORM_BRIDGE_CHAIN_KIND,{'bridges':[step.id for step in bridges]})
    return graph,planes,bridges,support,chain


class FormBridgeChainHistoryTest(TestCase):
    def test_graph_dependencies_remove_the_chain_without_cutting_unrelated_originals(self):
        graph,planes,bridges,_,chain=authored_chain()
        graph=graph.inserting(len(graph.features),[chain])
        self.assertEqual(feature_dependencies(chain),{step.id for step in bridges})
        self.assertEqual(graph.results[chain.id].source_ids,tuple(step.id for step in source_sequence(planes,bridges)))
        self.assertIn(chain.id,{identity for _,identity,_,_ in graph.surface_body_steps()})
        self.assertIsNone(graph.latest_solid_id)
        deleted={step.id for step in graph.deletion_order(planes[1].id)}
        self.assertTrue({chain.id,*[step.id for step in bridges]}<=deleted)
        self.assertNotIn(planes[0].id,deleted)
        self.assertNotIn(planes[-1].id,deleted)
        graph_without=graph.without_features([chain])
        self.assertNotIn(chain.id,graph_without.results)
        self.assertTrue(all(step.id in graph_without.results for step in (*planes,*bridges)))

    def test_graph_update_replays_all_members_and_suppressed_middle_cannot_reuse_old_shell(self):
        graph,planes,bridges,support,chain=authored_chain(axis='v',length=4)
        graph=graph.inserting(len(graph.features),[chain])
        old=graph.results[chain.id]
        point=old.source_faces[0].center()
        graph.edit(support.id,parameters={**support.parameters,'origin':[7.,-4.,7.]})
        moved=graph.results[chain.id]
        self.assertEqual(moved.source_ids,old.source_ids)
        self.assertAlmostEqual(moved.source_faces[0].center().X-point.X,4.,places=8)
        self.assertTrue(moved.shell.is_valid)
        graph.edit(planes[1].id,suppressed=True)
        self.assertIn(chain.id,graph.blocked)
        self.assertNotIn(chain.id,graph.results)
        self.assertNotIn(bridges[0].id,graph.results)
        self.assertNotIn(bridges[1].id,graph.results)
        self.assertIn(bridges[2].id,graph.results)
        graph.edit(planes[1].id,suppressed=False)
        self.assertEqual(graph.results[chain.id].source_ids,moved.source_ids)
        self.assertNotIn(chain.id,graph.blocked)

    def test_rejects_nonbridge_later_record_and_overlapping_active_chains(self):
        graph,planes,bridges,_,chain=authored_chain(length=4)
        wrong=Feature.create('Wrong member',FORM_BRIDGE_CHAIN_KIND,{'bridges':[bridges[0].id,planes[1].id]})
        with self.assertRaisesRegex(RebuildError,'ordered earlier editable bridges'):
            graph.inserting(len(graph.features),[wrong])
        with self.assertRaisesRegex(ValueError,'cannot refer to a later step'):
            graph.inserting(0,[chain])
        graph=graph.inserting(len(graph.features),[chain])
        another=Feature.create('Duplicate middle',FORM_BRIDGE_CHAIN_KIND,{'bridges':[step.id for step in bridges[1:]]})
        with self.assertRaisesRegex(RebuildError,'already belongs to an active open chain'):
            graph.inserting(len(graph.features),[another])
        graph.edit(chain.id,suppressed=True)
        fresh=graph.inserting(len(graph.features),[another])
        self.assertIn(another.id,fresh.results)

    def test_two_open_chains_cannot_hide_a_shared_middle_source_as_if_independent(self):
        graph,planes,bridges,_,_=authored_chain(length=5)
        first=Feature.create('First chain',FORM_BRIDGE_CHAIN_KIND,{'bridges':[step.id for step in bridges[:2]]})
        second=Feature.create('Second chain',FORM_BRIDGE_CHAIN_KIND,{'bridges':[step.id for step in bridges[2:]]})
        joined=graph.inserting(len(graph.features),[first])
        with self.assertRaisesRegex(RebuildError,'Form Plane already belongs'):
            joined.inserting(len(joined.features),[second])
        joined.edit(planes[0].id,suppressed=True)
        self.assertIn(first.id,joined.blocked)
        with self.assertRaisesRegex(RebuildError,'Form Plane already belongs'):
            joined.inserting(len(joined.features),[second])
        joined.edit(first.id,suppressed=True)
        self.assertIn(second.id,joined.inserting(len(joined.features),[second]).results)

    def test_snapshot_retains_original_member_order_and_rejects_downgrade(self):
        graph,planes,bridges,_,chain=authored_chain(length=5)
        graph=graph.inserting(len(graph.features),[chain])
        with TemporaryDirectory() as folder:
            fresh,old=(Path(folder,name) for name in ('chain.fcad','old.fcad'))
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],FORM_BRIDGE_CHAIN_ARCHIVE)
            for version in (FORM_BRIDGE_CHAIN_ARCHIVE-1,FORM_BRIDGE_QUILT_ARCHIVE):
                rewrite_manifest(fresh,old,lambda manifest:manifest.update(version=version))
                with self.assertRaisesRegex(ValueError,'Unsupported.*archive data'):
                    load_snapshot(old,include_feature_graph=True)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(),graph.to_data())
        shape=loaded.results[chain.id]
        self.assertEqual(shape.source_ids,tuple(step.id for step in source_sequence(planes,bridges)))
        self.assertEqual(len(shape.shell.faces()),9)
        self.assertEqual(len(shape.free_edges),20)


class FormBridgeChainSceneTest(TestCase):
    setUpClass=classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp=hosted.FormBridgeFinishSurfaceTest.setUp

    def test_chain_replaces_visible_constituents_but_each_remains_editable(self):
        graph,planes,bridges,_,chain=authored_chain()
        small=Feature.create('Одна оболочка',FORM_BRIDGE_QUILT_KIND,{},bridges[0].id)
        copy=Feature.create('Одна поверхность',FORM_PLANE_OUTPUT_KIND,{},planes[0].id)
        graph=graph.inserting(len(graph.features),[copy,small,chain])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)
        shown={key:visible for key,_,visible in self.scene.visible_rows()}
        self.assertTrue(shown[chain.id])
        self.assertFalse(any(shown[key] for key in (*graph.results[chain.id].source_ids,small.id,copy.id)))
        before=deepcopy(graph.to_data())
        self.assertTrue(self.scene.set_visible(small.id,True))
        self.assertTrue(self.scene.actors[small.id].GetVisibility())
        self.assertFalse(self.scene.actors[chain.id].GetVisibility())
        self.assertTrue(self.scene.actors[planes[-1].id].GetVisibility())
        self.assertTrue(self.scene.set_visible(chain.id,True))
        self.assertFalse(self.scene.actors[small.id].GetVisibility())
        self.assertEqual(graph.to_data(),before)
