"""Exact rectangular-chart Form mosaic with two-dimensional seam topology.

Each original editable Form Plane remains independent. The result uses its
certified spline chart, never triangulates or fits it. This bounded chart
network allows non-linear adjacency, holes and four-chart junctions; it is
not a general T-spline or extraordinary-vertex solver.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.form_plane import FORM_PLANE_KIND, form_chart, build_form_plane, _insert_row
from UI.model.form_plane_output import _copy_matches, copy_exact_form_face
from UI.model.form_bridge_quilt import (FormQuiltBoundary, FormQuiltRejected, _chart_boundary_edges, _SEAM_TOL)


FORM_MOSAIC_KIND = 'form_plane_mosaic_result'
FORM_MOSAIC_ARCHIVE = 894
_GEOMETRY_TOL = 1.e-9


@dataclass(frozen=True, slots=True)
class MosaicTile:
    owner: str
    column: int
    row: int


@dataclass(frozen=True, slots=True)
class MosaicReview:
    tiles: tuple
    faces: tuple
    edge_owners: tuple
    corner_owners: tuple


def mosaic_tiles(args):
    if (not isinstance(args, dict) or set(args) != {'tiles'} or
            not isinstance(raw := args['tiles'], list) or not 2 <= len(raw) <= 16):
        raise ValueError('Choose two to sixteen original Form Plane charts for a mosaic.')
    result = []
    for item in raw:
        if (not isinstance(item, dict) or set(item) != {'id', 'column', 'row'} or
                not isinstance(item['id'], str) or not 1 <= len(item['id']) <= 128 or
                any(type(item[axis]) is not int or not 0 <= item[axis] < 16 for axis in ('column', 'row'))):
            raise ValueError('Each mosaic tile needs its original ID and explicit nonnegative grid coordinates.')
        result.append(MosaicTile(item['id'], item['column'], item['row']))
    positions = {(tile.column, tile.row) for tile in result}
    if len(positions) != len(result) or len({tile.owner for tile in result}) != len(result):
        raise ValueError('Each original chart and mosaic grid cell must occur exactly once.')
    origin = next(iter(positions))
    connected = {origin}
    while True:
        next_cells = {neighbor for x, y in connected for neighbor in ((x+1,y),(x-1,y),(x,y+1),(x,y-1))
                      if neighbor in positions}
        if next_cells <= connected:
            break
        connected |= next_cells
    if connected != positions:
        raise ValueError('The Form mosaic must be connected by complete sides.')
    # A vertex-only diagonal contact produces a pinched, nonmanifold boundary.
    for x, y in {(x+dx,y+dy) for x,y in positions for dx,dy in ((0,0),(1,0),(0,1),(1,1))}:
        around = tuple((x+dx,y+dy) in positions for dx,dy in ((-1,-1),(0,-1),(-1,0),(0,0)))
        if around in ((True,False,False,True),(False,True,True,False)):
            raise ValueError('A diagonal-only Form mosaic corner would pinch the open boundary.')
    return tuple(result)


def _roles(tiles):
    edges, corners = defaultdict(list), defaultdict(list)
    for index, tile in enumerate(tiles):
        x,y = tile.column,tile.row
        for key, role in (((0,x,y),'u-'),((0,x+1,y),'u+'),((1,x,y),'v-'),((1,x,y+1),'v+')):
            edges[key].append((index, role))
        for dx,dy in ((0,0),(0,1),(1,0),(1,1)):
            corners[x+dx,y+dy].append((index, ('u+' if dx else 'u-', 'v+' if dy else 'v-')))
    return tuple(tuple(value) for value in edges.values()), tuple(tuple(value) for value in corners.values())


def _tile_chart(step):
    chart = form_chart(step.parameters)  # independently proves nonfolding XY chart
    x,y,_ = step.parameters['origin']
    width,height = step.parameters['span']
    rows = chart.native_rows
    # Convex hull + injective projection: each chart's image is confined to
    # its authored rectangle and meets the boundary only on its own sides.
    # This rejects extended or laterally stretched boundaries, not height edits.
    axes = ((x,x+width),(y,y+height))
    for j,row in enumerate(rows):
        for i,pole in enumerate(row):
            for k,position,count in ((0,i,len(row)),(1,j,len(rows))):
                low,high = axes[k]
                value = pole[k]
                if position == 0:
                    good = abs(value-low) <= _GEOMETRY_TOL
                elif position == count-1:
                    good = abs(value-high) <= _GEOMETRY_TOL
                else:
                    good = low+_GEOMETRY_TOL < value < high-_GEOMETRY_TOL
                if not good:
                    raise FormQuiltRejected('mosaic-hull', 'A Form mosaic chart left its original rectangular support.',
                                            features=(step.id,))
    return chart, axes


def _edge_curve(chart, side):
    if side[0] == 'u':
        i = 0 if side[1] == '-' else -1
        return chart.v_knots, tuple(row[i] for row in chart.native_rows)
    return chart.u_knots, chart.native_rows[0 if side[1] == '-' else -1]


def _common_basis(first,second):
    (a,ap),(b,bp) = first,second
    internal = sorted(set(a+b)-{0.,1.})
    for knot in internal:
        count = max(a.count(knot),b.count(knot))
        while a.count(knot) < count:
            ap = _insert_row(a,ap,knot)
            pos=bisect_right(a,knot); a=(*a[:pos],knot,*a[pos:])
        while b.count(knot) < count:
            bp = _insert_row(b,bp,knot)
            pos=bisect_right(b,knot); b=(*b[:pos],knot,*b[pos:])
    return a == b and len(ap) == len(bp) and all(math.dist(p,q) <= _GEOMETRY_TOL for p,q in zip(ap,bp,strict=True))


def review_mosaic_sources(args,features,results):
    from UI.model.surface_body import SurfaceBody
    tiles = mosaic_tiles(args)
    records = {step.id:step for step in features}
    sources = tuple(records.get(tile.owner) for tile in tiles)
    if any(step is None or step.suppressed or step.kind != FORM_PLANE_KIND for step in sources):
        raise ValueError('All original Form mosaic charts must remain active editable Form Planes.')
    support_id=sources[0].input_id
    support=results.get(support_id)
    if (any(step.input_id != support_id for step in sources) or
            (support_id is not None and not isinstance(support,cad.Plane))):
        raise ValueError('All Form mosaic tiles need the same original support plane.')
    charts,faces,intervals = [],[],({}, {})
    for tile,step in zip(tiles,sources,strict=True):
        body=results.get(step.id)
        if type(body) is not SurfaceBody or body.operation != FORM_PLANE_KIND:
            raise ValueError('Rebuild all original Form mosaic charts before finishing.')
        chart,axes=_tile_chart(step)
        expected=build_form_plane(step.parameters,support)
        if not _copy_matches(expected.face,body.face):
            raise FormQuiltRejected('mosaic-source','An original Form mosaic chart no longer matches its authored spline.',features=(step.id,))
        charts.append(chart); faces.append(body.face)
        for axis,station in enumerate((tile.column,tile.row)):
            axis_intervals=intervals[axis]
            current=axes[axis]
            if station in axis_intervals and any(abs(a-b)>_GEOMETRY_TOL for a,b in zip(current,axis_intervals[station],strict=True)):
                raise ValueError('Charts in one mosaic row or column need identical rectangular stations.')
            axis_intervals[station]=current
    for axis in intervals:
        for station,limits in axis.items():
            if station+1 in axis and abs(limits[1]-axis[station+1][0])>_GEOMETRY_TOL:
                raise ValueError('Adjacent mosaic grid stations must share their complete boundary.')
    edges,corners=_roles(tiles)
    for owners in edges:
        if len(owners)==2:
            (i,a),(j,b)=owners
            if not _common_basis(_edge_curve(charts[i],a),_edge_curve(charts[j],b)):
                raise FormQuiltRejected('mosaic-seam','The two original mosaic boundary splines do not match exactly.',
                    boundaries=tuple(FormQuiltBoundary(tiles[k].owner,side) for k,side in owners))
    return MosaicReview(tiles,tuple(faces),edges,corners)


def _corner(sides,role):
    candidates=tuple(v for v in sides[role[0]].vertices() if any(v.is_same(other) for other in sides[role[1]].vertices()))
    if len(candidates)!=1:
        raise ValueError('The Form mosaic lost an original chart corner.')
    return candidates[0]


def _match_chart(a,b):
    try:
        return _copy_matches(a,b)
    except (ValueError,Standard_Failure):
        return False


def review_mosaic_shell(shell,reviewed):
    from UI.model.surface_body import SewnSurfaceBody
    from UI.model.form_tolerance_findings import FormToleranceFinding, measured_face_tolerance, ordered_tolerance_findings
    tiles,faces=reviewed.tiles,reviewed.faces
    output=tuple(shell.faces())
    if not shell.is_valid or shell.wrapped.Closed() or shell.solids() or len(output)!=len(faces):
        raise ValueError('The Form mosaic must remain one valid open native shell.')
    candidates=tuple(tuple(i for i,f in enumerate(output) if _match_chart(original,f)) for original in faces)
    if any(len(indices)!=1 for indices in candidates) or len({indices[0] for indices in candidates})!=len(faces):
        raise ValueError('The Form mosaic changed an original native spline chart.')
    ordered=tuple(output[indices[0]] for indices in candidates)
    sides=tuple(_chart_boundary_edges(face) for face in ordered)
    edge_shapes=[]; free=[]; findings=[]
    for owners in reviewed.edge_owners:
        native=tuple(sides[i][role] for i,role in owners)
        identities=tuple(FormQuiltBoundary(tiles[i].owner,role) for i,role in owners)
        edge=native[0]
        if (any(not edge.is_same(other) for other in native[1:]) or
                any(edge.is_same(other) for other in edge_shapes)):
            raise FormQuiltRejected('mosaic-edge-ownership','The Form mosaic changed its reviewed edge ownership.',boundaries=identities)
        edge_shapes.append(edge)
        tolerance=BRep_Tool.Tolerance_s(edge.wrapped)
        if not math.isfinite(tolerance) or tolerance<0.:
            raise ValueError('The Form mosaic edge tolerance is invalid.')
        if tolerance>_SEAM_TOL:
            findings.append(FormToleranceFinding('seam' if len(native)==2 else 'boundary',tolerance,_SEAM_TOL,boundaries=identities))
        if len(native)==1: free.append(edge)
    if len(shell.edges())!=len(edge_shapes) or any(sum(e.is_same(other) for other in edge_shapes)!=1 for e in shell.edges()):
        raise ValueError('The Form mosaic has an unreviewed native edge.')
    vertex_shapes=[]
    for owners in reviewed.corner_owners:
        native=tuple(_corner(sides[i],role) for i,role in owners)
        corner=native[0]
        identities=tuple(FormQuiltBoundary(tiles[i].owner,side) for i,role in owners for side in role)
        if (any(not corner.is_same(other) for other in native[1:]) or
                any(corner.is_same(other) for other in vertex_shapes)):
            raise FormQuiltRejected('mosaic-corner-ownership','The Form mosaic changed its reviewed junction ownership.',boundaries=identities)
        vertex_shapes.append(corner)
        tolerance=BRep_Tool.Tolerance_s(corner.wrapped)
        if not math.isfinite(tolerance) or tolerance<0.:
            raise ValueError('The Form mosaic vertex tolerance is invalid.')
        if tolerance>_SEAM_TOL:
            findings.append(FormToleranceFinding('corner',tolerance,_SEAM_TOL,boundaries=identities,point=tuple(corner.center())))
    if len(shell.vertices())!=len(vertex_shapes) or any(sum(v.is_same(other) for other in vertex_shapes)!=1 for v in shell.vertices()):
        raise ValueError('The Form mosaic has an unreviewed native vertex.')
    for tile,face in zip(tiles,ordered,strict=True):
        if finding:=measured_face_tolerance(face,tile.owner,_SEAM_TOL): findings.append(finding)
    body=SewnSurfaceBody(shell,tuple(free),ordered,tuple(tile.owner for tile in tiles),operation=FORM_MOSAIC_KIND)
    return body,ordered_tolerance_findings(findings)


def build_form_mosaic(args,features,results):
    reviewed=review_mosaic_sources(args,features,results)
    try:
        copies=tuple(copy_exact_form_face(face,copy_error='Could not copy a mosaic chart.',match_error='The mosaic copy changed an exact chart.') for face in reviewed.faces)
        sewing=BRepBuilderAPI_Sewing(_SEAM_TOL,True,True,False,False)
        sewing.SetLocalTolerancesMode(False)
        for face in copies: sewing.Add(face.wrapped)
        sewing.Perform()
        result=sewing.SewedShape()
        if (result.IsNull() or result.ShapeType()!=TopAbs_SHELL or result.Closed() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
                or sewing.NbContigousEdges()!=sum(len(group)==2 for group in reviewed.edge_owners)
                or sewing.NbFreeEdges()!=sum(len(group)==1 for group in reviewed.edge_owners)):
            raise ValueError('Could not sew the exact reviewed two-dimensional mosaic topology.')
        body,findings=review_mosaic_shell(cad.Shell(TopoDS.Shell_s(result)),reviewed)
        if findings:
            raise FormQuiltRejected('mosaic-tolerance','The Form mosaic has excessive native tolerance.',findings=findings)
        return body
    except Standard_Failure as error:
        raise ValueError('The Form mosaic could not be certified by the geometry kernel.') from error


def review_saved_mosaic(step,features,results):
    """Diagnose the actual stored shell, never a freshly sewed stand-in."""
    from UI.model.surface_body import SewnSurfaceBody
    reviewed=review_mosaic_sources(step.parameters,features,results)
    actual=results.get(step.id)
    wanted=tuple(tile.owner for tile in reviewed.tiles)
    if (step.kind!=FORM_MOSAIC_KIND or step.suppressed or type(actual) is not SewnSurfaceBody
            or actual.operation!=FORM_MOSAIC_KIND or actual.source_ids!=wanted or not isinstance(actual.shell,cad.Shell)):
        raise FormQuiltRejected('mosaic-result','The saved Form mosaic is unavailable or changed its original chart identities.',features=(step.id,))
    body,findings=review_mosaic_shell(actual.shell,reviewed)
    if (len(actual.source_faces)!=len(body.source_faces)
            or any(not old.is_same(new) for old,new in zip(actual.source_faces,body.source_faces,strict=True))
            or len(actual.free_edges)!=len(body.free_edges)
            or any(sum(old.is_same(new) for old in actual.free_edges)!=1 for new in body.free_edges)):
        raise FormQuiltRejected('mosaic-record','The saved Form mosaic changed its recorded chart or free-edge identities.',features=(step.id,))
    for original,copied in zip(reviewed.faces,body.source_faces,strict=True):
        if (original.wrapped.IsPartner(copied.wrapped)
                or BRep_Tool.Surface_s(original.wrapped)==BRep_Tool.Surface_s(copied.wrapped)
                or any(a.wrapped.IsPartner(b.wrapped) for a in original.edges() for b in copied.edges())
                or any(a.wrapped.IsPartner(b.wrapped) for a in original.vertices() for b in copied.vertices())):
            raise FormQuiltRejected('mosaic-alias','The saved Form mosaic is not independent of its original chart.',features=(step.id,))
    return body,findings


def infer_mosaic_recipe(ids,features):
    """Infer only grid coordinates from explicitly selected original identities."""
    if (not isinstance(ids,(tuple,list)) or not 2<=len(ids)<=16 or
            any(not isinstance(key,str) for key in ids) or len(set(ids))!=len(ids)):
        raise ValueError('Choose two to sixteen original Form Plane charts for a mosaic.')
    records={step.id:step for step in features}
    selected=tuple(records.get(key) for key in ids)
    if any(step is None or step.suppressed or step.kind!=FORM_PLANE_KIND for step in selected):
        raise ValueError('All original Form mosaic charts must remain active editable Form Planes.')
    if len({step.input_id for step in selected})!=1:
        raise ValueError('All Form mosaic tiles need the same original support plane.')
    stations=[]
    for axis in (0,1):
        values=sorted(float(step.parameters['origin'][axis]) for step in selected)
        unique=[]
        for value in values:
            if not math.isfinite(value):
                raise ValueError('A Form mosaic origin is not finite.')
            if not unique or abs(value-unique[-1])>_GEOMETRY_TOL:
                unique.append(value)
        stations.append(tuple(unique))
    def index(value,axis):
        matches=[i for i,station in enumerate(stations[axis]) if abs(value-station)<=_GEOMETRY_TOL]
        if len(matches)!=1:
            raise ValueError('A Form mosaic chart has ambiguous grid coordinates.')
        return matches[0]
    tiles=[{'id':step.id,'column':index(step.parameters['origin'][0],0),
            'row':index(step.parameters['origin'][1],1)} for step in selected]
    # Store canonical physical grid order independent of checklist/pointer order.
    args={'tiles':sorted(tiles,key=lambda item:(item['row'],item['column']))}
    mosaic_tiles(args)
    return args


def reserved_mosaic_sources(features):
    """Reserve identities of active saved mosaics even if their replay is blocked."""
    from UI.model.form_t_junction import FORM_T_JUNCTION_KIND,t_junction_ids

    owners={tile.owner for step in features if step.kind==FORM_MOSAIC_KIND and not step.suppressed
            for tile in mosaic_tiles(step.parameters)}
    owners.update(key for step in features if step.kind==FORM_T_JUNCTION_KIND and not step.suppressed
                  for key in t_junction_ids(step.parameters))
    return owners


def mosaic_unavailable_sources(features):
    from UI.model.form_bridge import FORM_BRIDGE_KIND,bridge_options
    from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
    from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND,bridge_chain_ids,reserved_form_chain_owners
    reserved=reserved_mosaic_sources(features)
    records={step.id:step for step in features}
    for step in features:
        if step.suppressed:
            continue
        if step.kind==FORM_BRIDGE_CHAIN_KIND:
            reserved.update(reserved_form_chain_owners(bridge_chain_ids(step.parameters),features))
        elif step.kind==FORM_BRIDGE_QUILT_KIND:
            bridge=records.get(step.input_id)
            if bridge is not None and bridge.kind==FORM_BRIDGE_KIND:
                reserved.update((bridge.input_id,bridge_options(bridge.parameters)[0]))
    return reserved
