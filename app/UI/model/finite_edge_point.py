"""One strict authoring route shared by reviewed and preselected finite edges."""
import build123d as cad

from UI.model.construction_geometry import (
    CONIC_POINT_EDGES, POINT_CONIC_SPLINE, POINT_LINE_CONIC, POINT_LINE_SPLINE, POINT_TWO_CIRCLES,
    POINT_TWO_CONICS, SPLINE_POINT_EDGES, point_through_conic_and_native_spline,
    point_through_circular_edges, point_through_conic_edges, point_through_line_and_conic,
    point_through_line_and_native_spline,
)
from UI.model.geometry_references import make_reference
from UI.model.joint_edge_intersection import finite_edge_intersection
from UI.model.spline_pair_point import POINT_TWO_NATIVE_SPLINES, point_through_two_native_splines
from UI.model.reviewed_circle_point import (
    POINT_REVIEWED_CIRCLE_PAIR, REVIEW, circular_intersection_branches, review_circle_branch_parameters,
)

from UI.model.reviewed_line_conic import (
    POINT_REVIEWED_LINE_CONIC, REVIEW_LINE_CONIC, reviewed_line_conic_branches, review_line_conic_parameters,
)


from UI.model.reviewed_nonparallel_conics import (
    POINT_REVIEWED_NONPARALLEL_CONICS, REVIEW_NONPARALLEL_CONICS,
    reviewed_nonparallel_conic_branches, review_nonparallel_conics_parameters,
)


REVIEWED_BRANCH_METHODS = frozenset({POINT_REVIEWED_CIRCLE_PAIR, POINT_REVIEWED_LINE_CONIC, POINT_REVIEWED_NONPARALLEL_CONICS})
FINITE_EDGE_POINT_METHODS = frozenset({
    'point_two_edges', POINT_TWO_CIRCLES, POINT_TWO_CONICS, POINT_TWO_NATIVE_SPLINES, *REVIEWED_BRANCH_METHODS,
    POINT_CONIC_SPLINE, POINT_LINE_SPLINE, POINT_LINE_CONIC,
})


class NeedsReviewedEdgeBranch(ValueError):
    def __init__(self, message, options):
        super().__init__(message)
        self.options = options


def _review_options(method, edges):
    angled = (reviewed_nonparallel_conic_branches, review_nonparallel_conics_parameters, REVIEW_NONPARALLEL_CONICS)
    routes = {
        POINT_TWO_CIRCLES: ((circular_intersection_branches, review_circle_branch_parameters, REVIEW), angled),
        POINT_TWO_CONICS: (angled,),
        POINT_LINE_CONIC: ((reviewed_line_conic_branches, review_line_conic_parameters, REVIEW_LINE_CONIC),),
    }.get(method, ())
    for enumerate_branches, authorize, prompt in routes:
        try:
            return authorize,prompt,enumerate_branches(*edges)
        except ValueError:
            continue
    raise ValueError('This edge pair does not support a reviewed branch.')


def finite_edge_point_parameters(graph, source, shape, indices, *, branch=None):
    if (source is None or graph.results.get(source) is not shape or len(indices) != 2 or indices[0] == indices[1]):
        raise ValueError('Select two distinct model edges with one intersection.')
    available = shape.edges()
    if any(type(index) is not int or not 0 <= index < len(available) for index in indices):
        raise ValueError('A selected edge is unavailable.')
    edges = tuple(available[index] for index in indices)
    families = tuple(edge.geom_type for edge in edges)
    if all(family == cad.GeomType.LINE for family in families):
        method, cross = 'point_two_edges', finite_edge_intersection
    elif all(family == cad.GeomType.CIRCLE for family in families):
        method, cross = POINT_TWO_CIRCLES, point_through_circular_edges
    elif all(family in CONIC_POINT_EDGES for family in families):
        method, cross = POINT_TWO_CONICS, point_through_conic_edges
    elif all(family in SPLINE_POINT_EDGES for family in families):
        method, cross = POINT_TWO_NATIVE_SPLINES, point_through_two_native_splines
    elif any(family in SPLINE_POINT_EDGES for family in families):
        if any(family in CONIC_POINT_EDGES for family in families):
            method, cross = POINT_CONIC_SPLINE, point_through_conic_and_native_spline
        else:
            method, cross = POINT_LINE_SPLINE, point_through_line_and_native_spline
    else:
        method, cross = POINT_LINE_CONIC, point_through_line_and_conic
    if branch is not None:
        make,_,_ = _review_options(method,edges)
        return make(source,shape,graph.body_names.get(source),indices,branch)
    try:
        point = cross(*edges)
    except ValueError as original:
        try:
            _, prompt, options = _review_options(method,edges)
        except ValueError:
            raise original from None
        raise NeedsReviewedEdgeBranch(prompt,options) from None
    refs = [make_reference(source,shape,'edge',index,graph.body_names.get(source),body_frame=True)
            for index in indices]
    if any(not ref.get('body_frame') for ref in refs):
        raise ValueError('Each edge needs a unique stable body identity.')
    if method in (POINT_CONIC_SPLINE,POINT_TWO_NATIVE_SPLINES):
        for ref in refs:
            ref['track_survivors'] = False
    return {'method': method, 'references': refs}, point
