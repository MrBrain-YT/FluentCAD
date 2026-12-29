"""One reviewed terminal-rim owner persists across graph edits and archive replay."""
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
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS, PLANAR_SPLINE_ELLIPTIC_CLOSEST
from UI.model.sketch_spline_elliptic_inside_rim import PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_endpoint_rim import (
    PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_inside_rim_links import signature
from test_elliptic_spline_multi_rim_links import multi_rim_scene
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sketch_independent_surface_projection import dest_sketch, projection


def endpoint_rim_scene(*, starts=False):
    graph, datum, spline, face=multi_rim_scene()
    poles=['a','b','c']
    graph.edit(spline.id,parameters={
        'points': {'a':[.25,.78],'b':[2.2,.95],'c':[3.8,.72]},
        'entities':[{'type':'nurbs','degree':2,'points':poles[::-1] if starts else poles,
                     'weights':[1.,.86,1.],'knots':[0.,0.,0.,1.,1.,1.]}],
    })
    return graph,datum,graph.feature_step(spline.id),face


class EllipticSplineEndpointRimLinksTest(TestCase):
    def assertSameEdges(self, first, second):
        self.assertEqual([name for name,_ in first],[name for name,_ in second])
        np.testing.assert_allclose([points for _,points in first],[points for _,points in second],atol=1.e-8)

    def test_creation_never_relabels_single_crossing_as_through_visit(self):
        for starts in (False,True):
            with self.subTest(starts=starts):
                graph,_,source,face=endpoint_rim_scene(starts=starts)
                link,preview=projection(graph,source,face,closest=True)
                self.assertEqual(link['direction_mode'],PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST)
                self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS]['endpoint'],'start' if starts else 'end')
                self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS]['opening'],3)
                roles=['opening:3','projected'] if starts else ['projected','opening:3']
                self.assertEqual(link['section_roles'],roles)
                self.assertEqual([edge.geom_type.name for _,edge in preview.edges],
                                 ['CIRCLE','BEZIER'] if starts else ['BEZIER','CIRCLE'])
                pinned,_=projection(graph,source,face,closest=True,preserve_spline_elliptic_endpoint_rim=True)
                self.assertEqual(pinned[ELLIPTIC_SPLINE_WITNESS],link[ELLIPTIC_SPLINE_WITNESS])
                with self.assertRaisesRegex(ValueError,'Choose one saved elliptical'):
                    projection(graph,source,face,closest=True,preserve_spline_elliptic_endpoint_rim=True,
                               preserve_spline_elliptic_inside_rim=True)
                with self.assertRaises(ValueError):
                    projection(graph,source,face,closest=True,preserve_spline_elliptic_rim=True)

    def test_graph_keeps_last_good_endpoints_when_radius_removes_rim_then_heals(self):
        graph,datum,spline,face=endpoint_rim_scene()
        link,preview=projection(graph,spline,face,closest=True)
        graph,receiver=dest_sketch(graph,datum,link)
        first=signature(preview.edges)
        graph.set_parameters({'bore':1.68})
        edges=graph.results[receiver.id].linked_edges
        self.assertFalse(graph.link_issues)
        self.assertAlmostEqual(edges[-1][1].radius,1.68,places=8)
        updated=signature(edges)
        self.assertNotEqual(first,updated)
        graph.set_parameters({'bore':.3})
        self.assertIn(link['id'],graph.link_issues[receiver.id])
        self.assertSameEdges(updated,signature(graph.results[receiver.id].linked_edges))
        fresh,_=projection(graph,spline,face,closest=True)
        self.assertEqual(fresh['direction_mode'],PLANAR_SPLINE_ELLIPTIC_CLOSEST)
        with self.assertRaisesRegex(ValueError,'single circular opening'):
            projection(graph,spline,face,closest=True,preserve_spline_elliptic_endpoint_rim=True)
        graph.set_parameters({'bore':1.68})
        self.assertFalse(graph.link_issues)
        self.assertSameEdges(updated,signature(graph.results[receiver.id].linked_edges))

    def test_enlarging_same_hole_moves_splice_then_freezes_terminal_recipe_across_reopen(self):
        graph,datum,spline,face=endpoint_rim_scene()
        shortened=deepcopy(spline.parameters)
        shortened['points'].update(a=[1.85,.78],b=[2.825,.75])
        graph.edit(spline.id,parameters=shortened)
        link,fresh=projection(graph,spline,face,closest=True)
        graph,receiver=dest_sketch(graph,datum,link)
        first=signature(fresh.edges)
        graph.set_parameters({'bore':1.75})
        self.assertFalse(graph.link_issues)
        moved=signature(graph.results[receiver.id].linked_edges)
        self.assertNotEqual(first[0][1][-1],moved[0][1][-1])
        np.testing.assert_allclose(moved[0][1][-1],moved[1][1][0],atol=2.e-8)
        graph.set_parameters({'bore':2.4})
        self.assertIn(link['id'],graph.link_issues[receiver.id])
        different,_=projection(graph,spline,face,closest=True)
        self.assertEqual(different['direction_mode'],PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST)
        self.assertEqual(different[ELLIPTIC_SPLINE_WITNESS]['opening'],link[ELLIPTIC_SPLINE_WITNESS]['opening'])
        with TemporaryDirectory() as folder:
            filename=Path(folder,'pending-rim.fcad')
            save_snapshot(filename,None,[],[],feature_graph=graph)
            loaded=load_snapshot(filename,include_feature_graph=True)[-1]
        self.assertIn(link['id'],loaded.link_issues[receiver.id])
        self.assertSameEdges(moved,signature(loaded.results[receiver.id].linked_edges))
        loaded.set_parameters({'bore':1.45})
        self.assertFalse(loaded.link_issues)
        self.assertSameEdges(first,signature(loaded.results[receiver.id].linked_edges))

    def test_opposite_port_and_wrong_owner_must_never_pass_exact_replay(self):
        graph,_,spline,face=endpoint_rim_scene()
        link,_=projection(graph,spline,face,closest=True)
        wrong_port=deepcopy(link)
        wrong_port['section_topology'][0]['types'].reverse()
        wrong_port['section_roles'].reverse()
        wrong_port[ELLIPTIC_SPLINE_WITNESS]['endpoint']='start'
        wrong_owner=deepcopy(link)
        wrong_owner[ELLIPTIC_SPLINE_WITNESS]['opening']=1
        wrong_owner['section_roles'][-1]='opening:1'
        for forged in (wrong_port,wrong_owner):
            with self.subTest(witness=forged[ELLIPTIC_SPLINE_WITNESS]):
                validate_surface_projection(forged)
                with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'circular opening, original endpoint or directed spans'):
                    rebuild_surface_projection(forged,graph.results[spline.id],graph.results[face.id],None)
        wrong_port[ELLIPTIC_SPLINE_WITNESS]['endpoint']='end'
        with self.assertRaisesRegex(ValueError,'terminal circular opening witness'):
            validate_surface_projection(wrong_port)

    def test_archive_roundtrip_preserves_native_arc_and_rejects_earlier_format(self):
        graph,datum,spline,face=endpoint_rim_scene(starts=True)
        link,preview=projection(graph,spline,face,closest=True)
        graph,receiver=dest_sketch(graph,datum,link)
        with TemporaryDirectory() as folder:
            fresh,old=(Path(folder,name) for name in ('endpoint.fcad','older.fcad'))
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_ARCHIVE)
            rewrite_manifest(fresh,old,lambda manifest:manifest.update(version=PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old,include_feature_graph=True)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
        saved,=loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual({key:value for key,value in saved.items() if key!='fallback'},link)
        self.assertEqual(len(saved['fallback']['edges']),2)
        self.assertFalse(loaded.link_issues)
        self.assertSameEdges(signature(preview.edges),signature(loaded.results[receiver.id].linked_edges))

    def test_relink_preview_shows_only_original_ending_port_and_order(self):
        graph,datum,spline,face=endpoint_rim_scene()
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
            self.assertEqual(session.preview_link['direction_mode'],PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST)
            row,=session.review_rows
            self.assertEqual([(piece.native_type,piece.role) for piece in row.details],
                             [('BEZIER','projected'),('CIRCLE','opening:3')])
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
            self.assertIn('endpoint and directed spans',manager.status_callback.call_args.args[0])
            self.assertEqual(graph.to_data(),before)
        finally:
            session.close()
