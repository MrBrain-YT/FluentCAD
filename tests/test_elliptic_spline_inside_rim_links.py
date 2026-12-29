"""Directed native circular rim links survive only their approved geometry."""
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
from UI.model.sketch_spline_elliptic_inside_rim import (
    PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_multi_rim_links import multi_rim_scene
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sketch_independent_surface_projection import dest_sketch, projection


def inside_rim_scene():
    graph, datum, spline, face = multi_rim_scene()
    graph.edit(spline.id, parameters={
        'points': {'a': [3.15,.42], 'b': [3.6,.57], 'c': [4.1,.64], 'd': [4.45,.55], 'e': [4.85,.45]},
        'entities': [{'type':'nurbs', 'degree':2, 'points':['a','b','c','d','e'],
                      'weights':[1.,.88,1.,.92,1.], 'knots':[0.,0.,0.,.31,.31,1.,1.,1.]}],
    })
    return graph, datum, graph.feature_step(spline.id), face


def signature(edges):
    return [(name, tuple(tuple(edge.position_at(t)) for t in (0.,.4,1.))) for name,edge in edges]


class EllipticSplineInsideRimLinksTest(TestCase):
    def assertSameEdges(self, first, second):
        self.assertEqual([name for name,_ in first],[name for name,_ in second])
        np.testing.assert_allclose([points for _,points in first],[points for _,points in second],atol=1.e-8)

    def test_creation_preserves_the_original_span_knot_and_containing_opening(self):
        graph, _, spline, face = inside_rim_scene()
        link, geometry = projection(graph,spline,face,closest=True)
        self.assertEqual(link['direction_mode'],PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST)
        self.assertEqual(link['section_roles'],['opening:3','opening:3'])
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['CIRCLE','CIRCLE']}])
        witness=link[ELLIPTIC_SPLINE_WITNESS]
        self.assertEqual(witness['degrees'],[2,2])
        self.assertEqual(witness['opening'],3)
        self.assertEqual(witness['openings'],['circle','ellipse','circle'])
        pinned, _ = projection(graph,spline,face,closest=True,preserve_spline_elliptic_inside_rim=True)
        self.assertEqual(pinned[ELLIPTIC_SPLINE_WITNESS],witness)
        self.assertEqual(len(geometry.edges),2)
        self.assertLess((geometry.edges[0][1].position_at(1.)-geometry.edges[1][1].position_at(0.)).length,1.e-9)
        with self.assertRaisesRegex(ValueError,'Choose one saved elliptical'):
            projection(graph,spline,face,closest=True,preserve_spline_elliptic_inside_rim=True,
                       preserve_spline_elliptic_multi_rim=True)
        with self.assertRaisesRegex(ValueError,'enters an opening'):
            projection(graph,spline,face,closest=True,preserve_spline_elliptic=True)

    def test_cache_survives_loss_and_same_identity_recovers_after_radius_edit(self):
        graph, datum, spline, face = inside_rim_scene()
        link, initial = projection(graph,spline,face,closest=True)
        graph, receiving = dest_sketch(graph,datum,link)
        first = signature(initial.edges)
        graph.set_parameters({'bore':1.68})
        edges=graph.results[receiving.id].linked_edges
        self.assertFalse(graph.link_issues)
        self.assertAlmostEqual(edges[0][1].radius,1.68,places=8)
        updated=signature(edges)
        self.assertNotEqual(first,updated)
        graph.set_parameters({'bore':.2})
        self.assertIn(link['id'],graph.link_issues[receiving.id])
        self.assertSameEdges(updated,signature(graph.results[receiving.id].linked_edges))
        fresh,_=projection(graph,spline,face,closest=True)
        self.assertEqual(fresh['direction_mode'],PLANAR_SPLINE_ELLIPTIC_CLOSEST)
        with self.assertRaisesRegex(ValueError,'strictly over one circular opening'):
            projection(graph,spline,face,closest=True,preserve_spline_elliptic_inside_rim=True)
        graph.set_parameters({'bore':1.68})
        self.assertFalse(graph.link_issues)
        self.assertSameEdges(updated,signature(graph.results[receiving.id].linked_edges))

    def test_different_valid_opening_and_direction_witnesses_are_not_replayed(self):
        graph, _, spline, face=inside_rim_scene()
        link,_=projection(graph,spline,face,closest=True)
        original=link[ELLIPTIC_SPLINE_WITNESS]
        different_owner=deepcopy(link)
        different_owner[ELLIPTIC_SPLINE_WITNESS]['opening']=1
        different_owner['section_roles']=['opening:1','opening:1']
        wrong_direction=deepcopy(link)
        wrong_direction[ELLIPTIC_SPLINE_WITNESS]['sense']=-original['sense']
        wrong_spans=deepcopy(link)
        wrong_spans[ELLIPTIC_SPLINE_WITNESS]['degrees']=[3,2]
        for forged in (different_owner,wrong_direction,wrong_spans):
            with self.subTest(witness=forged[ELLIPTIC_SPLINE_WITNESS]):
                validate_surface_projection(forged)
                with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'circular opening, directed sense or native spans'):
                    rebuild_surface_projection(forged,graph.results[spline.id],graph.results[face.id],None)
        transient=deepcopy(link)
        transient['section_roles'][0]='opening:1'
        with self.assertRaisesRegex(ValueError,'fully interior circular opening witness'):
            validate_surface_projection(transient)

    def test_version_gate_and_save_load_keep_the_arc_endpoints(self):
        graph, datum, spline, face=inside_rim_scene()
        link, initial=projection(graph,spline,face,closest=True)
        graph, receiving=dest_sketch(graph,datum,link)
        with TemporaryDirectory() as folder:
            fresh,old=(Path(folder,name) for name in ('containing.fcad','old.fcad'))
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_ARCHIVE)
            rewrite_manifest(fresh,old,lambda manifest:manifest.update(version=PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        restored, = reopened.feature_step(receiving.id).parameters['links']
        self.assertEqual({key:value for key,value in restored.items() if key != 'fallback'},link)
        self.assertEqual(len(restored['fallback']['edges']),2)
        self.assertSameEdges(signature(initial.edges),signature(reopened.results[receiving.id].linked_edges))

    def test_relink_preview_preserves_the_original_sense_and_native_piece_rows(self):
        graph, datum, spline, face=inside_rim_scene()
        original,_=projection(graph,spline,face,closest=True)
        graph, receiving=dest_sketch(graph,datum,original)
        before=graph.to_data()
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,receiving.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a, **kw: Mock())
        manager.refresh_camera_clipping=Mock()
        manager.status_callback=Mock()

        def relink():
            session=SketchSurfaceProjectionSession(manager,spline.id,face.id,lambda:('closest',None),
                                                   repair_id=original['id'])
            session.source=next(iter(session.lines))
            session.face=0
            return session

        session=relink()
        try:
            session._preview_faces((0,))
            self.assertEqual(session.preview_link['direction_mode'],PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST)
            row,=session.review_rows
            self.assertEqual([(piece.native_type,piece.role) for piece in row.details],
                             [('CIRCLE','opening:3'),('CIRCLE','opening:3')])
            self.assertEqual(graph.to_data(),before)
        finally:
            session.close()

        reflected=deepcopy(spline.parameters)
        reflected['entities'][0]['points'].reverse()
        reflected['entities'][0]['weights'].reverse()
        reflected['entities'][0]['knots']=[1.-t for t in reversed(reflected['entities'][0]['knots'])]
        graph.edit(spline.id,parameters=reflected)
        self.assertIn(original['id'],graph.link_issues[receiving.id])
        different,_=projection(graph,spline,face,closest=True)
        self.assertEqual(different[ELLIPTIC_SPLINE_WITNESS]['sense'],-original[ELLIPTIC_SPLINE_WITNESS]['sense'])
        before=graph.to_data()
        session=relink()
        try:
            session._preview_faces((0,))
            self.assertFalse(session.preview_links)
            self.assertFalse(session.review_rows)
            self.assertIn('directed sense',manager.status_callback.call_args.args[0])
            self.assertEqual(graph.to_data(),before)
        finally:
            session.close()
