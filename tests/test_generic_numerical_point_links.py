"""Numerical nearest points keep typed original references and honest loss semantics."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.project_to_surface import (
    make_generic_numerical_point_projection,make_generic_numerical_vertex_projection,
    validate_surface_projection,rebuild_surface_projection,SurfaceProjectionReferenceLost,
)
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_NUMERICAL_NAMED_POINT_CLOSEST,GENERIC_NUMERICAL_DATUM_POINT_CLOSEST,
    GENERIC_NUMERICAL_VERTEX_CLOSEST,GENERIC_NUMERICAL_POINT_ARCHIVE,
    closest_generic_trimmed_point,
)
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import copy_with_version
from test_exact_spline_bounded_opening_links import body
from test_generic_trimmed_closest import mixed_trim
from test_rational_bspline_point_links import top
from test_sheet_base_flange import archive_version
from test_chamfered_rational_bspline_point_projection import TRIMMED,bevel_query
from test_sketch_rational_bspline_point_projection import chart,face,normal_query
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_spline_projection_openings import with_openings
from test_sketch_planar_datum_projection import point_params
from test_tracked_generic_trim_sections import frozen


def fixture():
    surface,support=mixed_trim()
    stock=body('Смешанная исходная обрезка',support)
    alternate=body('Изменённая обрезка',with_openings(polygonal_face(surface,TRIMMED),
                    ((2.65,3.,-.7,-.3),(4.1,4.45,-.65,-.25))))
    moving=Feature.create('Положение исходной грани','move',{'translation':[0.,0.,0.]},stock.id)
    interior,named_query=normal_query(surface,(3.5,-.4),.12)
    _,datum_query=normal_query(surface,(4.38,-.4),.12)
    _,bevel,vertex_query=bevel_query(surface,*TRIMMED[2:4],.37)
    source_plane=Feature.create('Плоскость точки','datum_plane',{'origin':[0.,0.,named_query.Z]})
    named=Feature.create('Именованная точка','planar_sketch',
                         {'points':{'source':[named_query.X,named_query.Y]},'entities':[]},source_plane.id)
    datum=Feature.create('Точка у отверстия','datum_point',point_params(*datum_query))
    vertex_stock=frozen('Тело исходной вершины',cad.Solid.make_box(.2,.2,.2,cad.Plane(origin=tuple(vertex_query))))
    vertex_move=Feature.create('Положение вершины','move',{'translation':[0.,0.,0.]},vertex_stock.id)
    plane=Feature.create('Плоскость приёмника','datum_plane',{})
    receiver=Feature.create('Численные ближайшие точки','planar_sketch',{'entities':[]},plane.id)
    graph=FeatureGraph([stock,alternate,moving,source_plane,named,datum,vertex_stock,vertex_move,plane,receiver])
    vertex_index,=(i for i,v in enumerate(graph.results[vertex_move.id].vertices()) if (v.center()-vertex_query).length<1.e-7)
    return graph,stock,alternate,moving,source_plane,named,datum,vertex_stock,vertex_move,plane,receiver,vertex_index,(interior,datum_query,bevel)


def create_links(graph,moving,named,datum,vertex_move,vertex_index):
    target=(moving.id,graph.results[moving.id],top(graph,moving),graph.body_names[moving.id])
    a=make_generic_numerical_point_projection(named.id,graph.results[named.id],*target,point_name='source')
    b=make_generic_numerical_point_projection(datum.id,graph.results[datum.id],*target)
    c=make_generic_numerical_vertex_projection(vertex_move.id,graph.results[vertex_move.id],graph.body_names[vertex_move.id],vertex_index,*target)
    return a,b,c


def assert_points(test,actual,expected):
    test.assertEqual(len(actual),len(expected))
    for a,b in zip(actual,expected,strict=True):
        test.assertLess((a-b).length,3.e-6)


class GenericNumericalPointLinksTest(TestCase):
    def test_named_datum_and_vertex_move_and_reopen_exact_typed_references(self):
        graph,stock,alternate,moving,source_plane,named,datum,vertex_stock,vertex_move,plane,receiver,vertex_index,expected=fixture()
        pairs=create_links(graph,moving,named,datum,vertex_move,vertex_index)
        links=[record for record,_ in pairs]
        self.assertEqual([link['direction_mode'] for link in links],
                         [GENERIC_NUMERICAL_NAMED_POINT_CLOSEST,GENERIC_NUMERICAL_DATUM_POINT_CLOSEST,GENERIC_NUMERICAL_VERTEX_CLOSEST])
        points=[geometry.points[0] for _,geometry in pairs]
        self.assertEqual([geometry.numerical_point_review[0] for _,geometry in pairs],['surface','edge','edge'])
        target=graph.results[moving.id].faces()[top(graph,moving)]
        hole=closest_generic_trimmed_point(expected[1],target)
        assert_points(self,points,[expected[0],hole.point,expected[2]])
        self.assertTrue(any(hole.owners[0].is_same(edge) for wire in target.inner_wires() for edge in wire.edges()))
        self.assertTrue(all(link['target_face']['version']==3 and not link['target_face']['track_survivors'] for link in links))
        self.assertFalse(links[2]['source_vertex']['track_survivors'])
        graph.edit(receiver.id,parameters={'entities':[],'links':links})
        self.assertEqual(feature_dependencies(graph.feature_step(receiver.id)),{moving.id,named.id,datum.id,vertex_move.id,plane.id})
        offset=cad.Vector(.12,.07,.03)
        graph.edit(moving.id,parameters={'translation':list(offset)})
        graph.edit(vertex_move.id,parameters={'translation':list(offset)})
        graph.edit(source_plane.id,parameters={**source_plane.parameters,'origin':list(cad.Vector(*source_plane.parameters['origin'])+offset)})
        graph.edit(datum.id,parameters=point_params(*(expected[1]+offset)))
        graph.edit(plane.id,parameters={'origin':[1.,2.,9.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        assert_points(self,graph.results[receiver.id].linked_points,[point+offset for point in points])
        for link in graph.feature_step(receiver.id).parameters['links']:
            validate_surface_projection(link)
        with TemporaryDirectory() as work:
            fresh,old=map(lambda name:Path(work)/name,('numerical.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_NUMERICAL_POINT_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,GENERIC_NUMERICAL_POINT_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(old)
        self.assertEqual(loaded.to_data(),graph.to_data())
        self.assertFalse(lost_projections(loaded,receiver.id))
        assert_points(self,loaded.results[receiver.id].linked_points,[point+offset for point in points])

    def test_actual_lost_donor_and_renamed_source_keep_unresolved_points_without_exact_freeze(self):
        graph,stock,alternate,moving,source_plane,named,datum,vertex_stock,vertex_move,plane,receiver,vertex_index,_=fixture()
        pairs=create_links(graph,moving,named,datum,vertex_move,vertex_index)
        links=[record for record,_ in pairs]
        points=[geometry.points[0] for _,geometry in pairs]
        graph.edit(receiver.id,parameters={'entities':[],'links':links})
        with self.assertRaisesRegex(ValueError,'not a certified exact point'):
            detach_sketch_links(graph,receiver.id,[links[0]['id']])
        graph.edit(moving.id,input_id=alternate.id)
        rows=lost_projections(graph,receiver.id)
        self.assertEqual({row.identifier for row in rows},{link['id'] for link in links})
        self.assertTrue(all(not row.can_relink and not row.can_break for row in rows))
        assert_points(self,graph.results[receiver.id].linked_points,points)
        with TemporaryDirectory() as work:
            file=Path(work)/'lost.fcad'
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(file,include_feature_graph=True)[-1]
        assert_points(self,opened.results[receiver.id].linked_points,points)
        self.assertEqual(len(lost_projections(opened,receiver.id)),3)
        opened.edit(moving.id,input_id=stock.id)
        self.assertFalse(lost_projections(opened,receiver.id))
        opened.edit(named.id,parameters={'entities':[],'points':{'newname':[0.,0.]}})
        row,=lost_projections(opened,receiver.id)
        self.assertEqual(row.identifier,links[0]['id'])
        self.assertFalse(row.can_relink)
        opened.edit(named.id,parameters=deepcopy(named.parameters))
        self.assertFalse(lost_projections(opened,receiver.id))
        assert_points(self,opened.results[receiver.id].linked_points,points)

    def test_ambiguity_refuses_and_malformed_typed_recipes_never_substitute_kind(self):
        graph,stock,alternate,moving,source_plane,named,datum,vertex_stock,vertex_move,plane,receiver,vertex_index,_=fixture()
        pairs=create_links(graph,moving,named,datum,vertex_move,vertex_index)
        a,b,c=[record for record,_ in pairs]
        for record,mutators in ((a,(lambda link:link.pop('point_name'),lambda link:link.update(point_name='@control'),
                                   lambda link:link.update(kind='datum_point'))),
                               (b,(lambda link:link.update(direction_mode=GENERIC_NUMERICAL_NAMED_POINT_CLOSEST),
                                   lambda link:link.update(point_name='source'))),
                               (c,(lambda link:link.pop('source_vertex'),
                                   lambda link:link['source_vertex'].update(track_survivors=True)))):
            for change in mutators:
                altered=deepcopy(record)
                change(altered)
                with self.assertRaises(ValueError):
                    validate_surface_projection(altered)
        folded=chart(folded=True)
        other=body('Поверхность с двумя равноудалёнными ветвями',face(folded))
        left=cad.Vector(folded.Value(2.65,.5).Coord())
        query=cad.Vector(0.,left.Y,4.)
        graph=graph.inserting(len(graph.features)-1,[other])
        graph.edit(datum.id,parameters=point_params(*query))
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_generic_numerical_point_projection(datum.id,graph.results[datum.id],other.id,
                graph.results[other.id],top(graph,other),graph.body_names[other.id])
