"""Archived opt-in approximation across a periodic native surface chart."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (
    make_generic_closest_curve_projection,named_surface_projection_curves,
    rebuild_surface_projection,validate_surface_projection,SurfaceProjectionReferenceLost,
)
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_PERIODIC_CHART,GENERIC_APPROXIMATE_PERIODIC_ARCHIVE,GENERIC_APPROXIMATE_TOLERANCE,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import copy_with_version
from test_sheet_base_flange import archive_version
from test_tracked_generic_trim_sections import frozen
from test_generic_approximate_closest_links import assert_reference_only


def fixture():
    body=cad.Solid.make_cylinder(4.,6.)
    original=frozen('Исходная цилиндрическая грань',body)
    changed=frozen('Цилиндр с вырезом',body.cut(cad.Solid.make_box(2.,.008,.4,cad.Plane(origin=(2.8,.123,2.8)))))
    move=Feature.create('Положение исходного цилиндра','move',{'translation':[0.,0.,0.]},original.id)
    plane=Feature.create('Плоскость исходной линии','datum_plane',
                         {'origin':[6.,0.,0.],'normal':[1.,0.,0.],'x_dir':[0.,1.,0.]})
    source=Feature.create('Исходная линия через периодический шов','planar_sketch',
                          {'points':{'a':[-2.,2.],'b':[2.,4.]},'entities':[{'type':'line','points':['a','b']}]},plane.id)
    receiving=Feature.create('Независимая принимающая плоскость','datum_plane',{})
    sketch=Feature.create('Приближённая кривая','planar_sketch',{'entities':[]},receiving.id)
    graph=FeatureGraph([original,changed,move,plane,source,receiving,sketch])
    return graph,original,changed,move,plane,source,receiving,sketch


def arguments(graph,source,target):
    key,=dict(named_surface_projection_curves(graph.results[source.id]))
    shape=graph.results[target.id]
    index,=(i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.CYLINDER)
    return source.id,graph.results[source.id],key,target.id,shape,index,graph.body_names[target.id]


class GenericPeriodicClosestLinksTest(TestCase):
    def test_explicit_periodic_flag_replays_named_reference_and_archive_892(self):
        graph,original,changed,move,plane,source,receiving,sketch=fixture()
        args=arguments(graph,source,move)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_generic_closest_curve_projection(*args)
        link,preview=make_generic_closest_curve_projection(*args,tolerance=.001,allow_periodic=True)
        self.assertIs(link[GENERIC_APPROXIMATE_PERIODIC_CHART],True)
        self.assertEqual(preview.approximation_review[0],.001)
        self.assertLessEqual(preview.approximation_review[1],.001)
        key,edge=preview.edges[0]
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        assert_reference_only(self,graph.results[sketch.id],key)
        bad=deepcopy(link)
        bad.pop(GENERIC_APPROXIMATE_PERIODIC_CHART)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'periodic chart'):
            rebuild_surface_projection(bad,graph.results[source.id],graph.results[move.id],graph.body_names[move.id])
        for bad_flag in (False,0,'true'):
            with self.assertRaises(ValueError):
                validate_surface_projection({**link,GENERIC_APPROXIMATE_PERIODIC_CHART:bad_flag})
        delta=cad.Vector(.12,.03,.24)
        graph.edit(move.id,parameters={'translation':list(delta)})
        graph.edit(plane.id,parameters={**plane.parameters,'origin':list(cad.Vector(*plane.parameters['origin'])+delta)})
        graph.edit(receiving.id,parameters={'origin':[0.,5.,8.]})
        self.assertFalse(lost_projections(graph,sketch.id))
        rebuilt=graph.results[sketch.id].linked_edges[0]
        self.assertEqual(rebuilt[0],key)
        for t in (0.,.17,.54,.81,1.):
            self.assertLess((edge.position_at(t)+delta-rebuilt[1].position_at(t)).length,3.e-6)
        with TemporaryDirectory() as work:
            fresh,old=map(lambda name:Path(work)/name,('periodic.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_APPROXIMATE_PERIODIC_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,GENERIC_APPROXIMATE_PERIODIC_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(old)
        self.assertFalse(lost_projections(loaded,sketch.id))
        assert_reference_only(self,loaded.results[sketch.id],key)
        loaded.edit(move.id,input_id=changed.id)
        row,=lost_projections(loaded,sketch.id)
        self.assertFalse(row.can_relink)
        self.assertFalse(row.can_break)
        cached=loaded.results[sketch.id].linked_edges[0]
        self.assertEqual(cached[0],key)
        self.assertLess((cached[1].position_at(.52)-rebuilt[1].position_at(.52)).length,3.e-6)
        loaded.edit(move.id,input_id=original.id)
        self.assertFalse(lost_projections(loaded,sketch.id))
