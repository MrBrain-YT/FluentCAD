"""Both initial circular end owners remain pinned during edits and relink."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS
from UI.model.sketch_spline_elliptic_endpoint_rim import PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
    PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_inside_rim_links import signature
from test_elliptic_spline_multi_rim_links import multi_rim_scene
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sketch_independent_surface_projection import dest_sketch, projection


def two_endpoint_scene():
    graph,datum,spline,face=multi_rim_scene()
    graph.edit(spline.id,parameters={
        'points': {'a':[-4.,.75],'b':[.1,1.05],'c':[4.,.9]},
        'entities':[{'type':'nurbs','degree':2,'points':['a','b','c'],
                     'weights':[1.,.96,1.],'knots':[0.,0.,0.,1.,1.,1.]}],
    })
    return graph,datum,graph.feature_step(spline.id),face


class EllipticSplineTwoEndpointRimsLinksTest(TestCase):
    def assertSameEdges(self, first, second):
        self.assertEqual([name for name,_ in first],[name for name,_ in second])
        np.testing.assert_allclose([points for _,points in first],[points for _,points in second],atol=1.e-8)

    def test_radius_edit_only_moves_owned_end_and_loss_keeps_last_verified_chain(self):
        graph,datum,spline,face=two_endpoint_scene()
        link,preview=projection(graph,spline,face,closest=True)
        self.assertEqual(link['direction_mode'],PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST)
        self.assertEqual(link['section_roles'],['opening:1','projected','opening:3'])
        approved=link[ELLIPTIC_SPLINE_WITNESS]['ends']
        self.assertEqual([owner for owner,_ in approved],[1,3])
        graph,receiver=dest_sketch(graph,datum,link)
        first=signature(preview.edges)
        graph.set_parameters({'bore':1.68})
        self.assertFalse(graph.link_issues)
        moved=signature(graph.results[receiver.id].linked_edges)
        self.assertSameEdges(first[:1],moved[:1])
        self.assertNotEqual(first[-1][1],moved[-1][1])
        graph.set_parameters({'bore':.35})
        self.assertIn(link['id'],graph.link_issues[receiver.id])
        self.assertSameEdges(moved,signature(graph.results[receiver.id].linked_edges))
        fresh,_=projection(graph,spline,face,closest=True)
        self.assertEqual(fresh['direction_mode'],PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST)
        self.assertEqual(fresh['section_roles'],['opening:1','projected'])
        with self.assertRaisesRegex(ValueError,'different circular openings'):
            projection(graph,spline,face,closest=True,preserve_spline_elliptic_two_endpoint_rims=True)
        graph.set_parameters({'bore':1.68})
        self.assertFalse(graph.link_issues)
        self.assertSameEdges(moved,signature(graph.results[receiver.id].linked_edges))

    def test_reverse_owner_record_is_structurally_valid_but_not_approved_for_same_source(self):
        graph,_,spline,face=two_endpoint_scene()
        link,_=projection(graph,spline,face,closest=True)
        forged=deepcopy(link)
        forged[ELLIPTIC_SPLINE_WITNESS]['ends'].reverse()
        forged['section_roles'].reverse()
        validate_surface_projection(forged)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'circular end owners'):
            rebuild_surface_projection(forged,graph.results[spline.id],graph.results[face.id],None)
        forged[ELLIPTIC_SPLINE_WITNESS]['ends'][1]=forged[ELLIPTIC_SPLINE_WITNESS]['ends'][0]
        with self.assertRaisesRegex(ValueError,'two-end circular opening witness'):
            validate_surface_projection(forged)

    def test_archive_gate_roundtrip_keeps_three_edges_and_both_owners(self):
        graph,datum,spline,face=two_endpoint_scene()
        link,preview=projection(graph,spline,face,closest=True)
        graph,receiver=dest_sketch(graph,datum,link)
        with TemporaryDirectory() as folder:
            fresh,old=(Path(folder,name) for name in ('paired-ends.fcad','old.fcad'))
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE)
            rewrite_manifest(fresh,old,lambda manifest:manifest.update(version=PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old,include_feature_graph=True)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
        saved,=loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual({key:value for key,value in saved.items() if key != 'fallback'},link)
        self.assertEqual(len(saved['fallback']['edges']),3)
        self.assertFalse(loaded.link_issues)
        self.assertSameEdges(signature(preview.edges),signature(loaded.results[receiver.id].linked_edges))

    def test_relink_retains_both_separate_rows_and_cannot_swap_owner_order(self):
        graph,datum,spline,face=two_endpoint_scene()
        link,_=projection(graph,spline,face,closest=True)
        graph,receiver=dest_sketch(graph,datum,link)
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,receiver.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a, **kw: Mock())
        manager.refresh_camera_clipping=Mock()
        manager.status_callback=Mock()

        def relink():
            session=SketchSurfaceProjectionSession(manager,spline.id,face.id,lambda:('closest',None),
                                                   repair_id=link['id'])
            session.source=next(iter(session.lines))
            session.face=0
            return session

        session=relink()
        try:
            session._preview_faces((0,))
            self.assertEqual(session.preview_link['direction_mode'],PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST)
            row,=session.review_rows
            self.assertEqual([(piece.native_type,piece.role) for piece in row.details],
                             [('CIRCLE','opening:1'),('BEZIER','projected'),('CIRCLE','opening:3')])
        finally:
            session.close()
        changed=deepcopy(spline.parameters)
        changed['entities'][0]['points'].reverse()
        graph.edit(spline.id,parameters=changed)
        self.assertIn(link['id'],graph.link_issues[receiver.id])
        before=graph.to_data()
        session=relink()
        try:
            session._preview_faces((0,))
            self.assertFalse(session.preview_links)
            self.assertIn('both original circular end owners',manager.status_callback.call_args.args[0])
            self.assertEqual(graph.to_data(),before)
        finally:
            session.close()
