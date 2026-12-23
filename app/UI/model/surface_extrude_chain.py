"""An exact open shell extruded from one reviewed, simple sketch chain."""
import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_Sewing
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.shell_region_bookmark import extrusion_span_id
from UI.model.sketch_offset import order_offset_chain
from UI.model.surface_extrude_extent import (
    get_surface_extrude_target, surface_extrude_distance_key, surface_extrude_span, without_surface_extrude_extent,
)
from UI.model.surface_extrude_target import EXTRUDE_ANGLED_KINDS, angled_surface_faces

SURFACE_EXTRUDE_CHAIN = 'native_surface_extrude_chain'
SURFACE_EXTRUDE_CHAIN_ARCHIVE = 462
_MAX_SEGMENTS = 24
_TOL = 1.e-7


def surface_extrude_chain_record(parameters):
    if SURFACE_EXTRUDE_CHAIN not in parameters:
        return None
    distance_keys = surface_extrude_distance_key(parameters)
    parameters = without_surface_extrude_extent(parameters)
    row=parameters[SURFACE_EXTRUDE_CHAIN]
    if (set(parameters) != {SURFACE_EXTRUDE_CHAIN} | distance_keys or not isinstance(row,dict)
            or set(row) != {'segments','seed','closed'} or type(row['closed']) is not bool
            or not isinstance(row['segments'],list) or not 2<=len(row['segments'])<=_MAX_SEGMENTS
            or any(not isinstance(item,dict) or set(item)!={'key','reverse'} or not isinstance(item['key'],str)
                   or not 1<=len(item['key'])<=1024 or type(item['reverse']) is not bool
                   for item in row['segments'])):
        raise ValueError('Select a reviewed Surface Extrude chain of two to 24 named segments.')
    keys = {item['key'] for item in row['segments']}
    if len(keys)!=len(row['segments']) or not isinstance(row['seed'],str) or row['seed'] not in keys:
        raise ValueError('Select a reviewed Surface Extrude chain of two to 24 named segments.')
    return row


def _chain(sketch, keys, seed):
    from UI.model.surface_body import resolve_surface_extrusion_segment

    if (not isinstance(keys,(list,tuple)) or not 2<=len(keys)<=_MAX_SEGMENTS or
            any(not isinstance(key,str) or not 1<=len(key)<=1024 for key in keys)
            or len(set(keys))!=len(keys) or seed not in keys):
        raise ValueError('Select a reviewed Surface Extrude chain of two to 24 named segments.')
    choices = {key:resolve_surface_extrusion_segment(sketch,key) for key in (seed,*(k for k in keys if k!=seed))}
    try:
        order = order_offset_chain({key:item[0] for key,item in choices.items()},seed)
    except ValueError as exc:
        raise ValueError('Surface Extrude needs one connected sketch chain without branches.') from exc
    directed = tuple((key,choices[key][0].reversed() if flip else choices[key][0],choices[key][1])
                     for key,flip in order)
    edges = tuple(edge for _,edge,_ in directed)
    if any((a.end_point()-b.start_point()).length>_TOL for a,b in zip(edges,edges[1:])):
        raise ValueError('The selected extrusion chain has a gap at an original joint.')
    closed = (edges[-1].end_point()-edges[0].start_point()).length<=_TOL
    _certify_simple(edges,closed)
    return {'seed':seed,'segments':[{'key':key,'reverse':flip} for key,flip in order],'closed':closed},directed


def _crossing(first, second):
    copies = [BRepBuilderAPI_Copy(edge.wrapped,True,False) for edge in (first,second)]
    if not all(copy.IsDone() for copy in copies):
        raise ValueError('Could not verify the original sketch joints.')
    builder=BRepAlgoAPI_Section(copies[0].Shape(),copies[1].Shape(),True)
    if not builder.IsDone():
        raise ValueError('Could not verify the original sketch joints.')
    native=builder.Shape()
    if native.IsNull():
        return (),()
    geometry=cad.Compound(native)
    return tuple(geometry.edges()),tuple(vertex.center() for vertex in geometry.vertices())


def _certify_simple(edges, closed):
    bounds = [edge.bounding_box(optimal=True) for edge in edges]
    for i,a in enumerate(edges):
        for j,b in enumerate(edges[i+1:],i+1):
            joints=[]
            if j == i+1:
                joints.append(a.end_point())
            if closed and i == 0 and j == len(edges)-1:
                joints.append(a.start_point())
            if not joints and any(
                    tuple(bounds[i].max)[k]+_TOL < tuple(bounds[j].min)[k] or tuple(bounds[j].max)[k]+_TOL < tuple(bounds[i].min)[k]
                    for k in range(3)):
                continue
            overlap,points=_crossing(a,b)
            if (overlap or any(all((point-joint).length>_TOL for joint in joints) for point in points)
                    or any(all((point-joint).length>_TOL for point in points) for joint in joints)):
                raise ValueError('The surface extrusion chain crosses, overlaps or has an unverified joint.')


def prepare_surface_extrusion_chain(sketch, keys):
    if not keys:
        raise ValueError('Select a reviewed Surface Extrude chain of two to 24 named segments.')
    return _chain(sketch,keys,keys[0])[0]



def _same_seam(edge, point, direction):
    if edge.geom_type != cad.GeomType.LINE:
        # A ruled chart can store its exact linear V side as a rational
        # degree-one curve. A genuinely curved join is not a valid seam.
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        if edge.geom_type == cad.GeomType.BSPLINE:
            curve = adaptor.BSpline()
        elif edge.geom_type == cad.GeomType.BEZIER:
            curve = adaptor.Bezier()
        else:
            return False
        if curve.Degree() != 1 or curve.NbPoles() != 2 or min(curve.Weight(1), curve.Weight(2)) <= 0.:
            return False
    a,b=edge.start_point(),edge.end_point()
    end=point+direction
    return ((a-point).length <= _TOL and (b-end).length <= _TOL
            or (b-point).length <= _TOL and (a-end).length <= _TOL)


def extrude_reviewed_chain(sketch, parameters, number, *, target=None):
    from UI.model.surface_body import EXTRUDE_SURFACE_KIND, _extrude_native_segment

    saved=surface_extrude_chain_record(parameters)
    keys=[item['key'] for item in saved['segments']]
    rebuilt,directed=_chain(sketch,keys,saved['seed'])
    if rebuilt != saved:
        raise ValueError('An edited spline changed the reviewed Surface Extrude chain order or closure.')
    from UI.model.axial_open_wall import axial_open_chain_from_edges
    from UI.model.axial_surface_wall import axial_polygon_from_edges

    polygon = None
    edges = tuple(edge for _, edge, _ in directed)
    reference = get_surface_extrude_target(parameters)
    if reference is not None and reference['kind'] in EXTRUDE_ANGLED_KINDS:
        pieces, end_seams = angled_surface_faces(sketch, edges, reference, target)
    else:
        start, distance = surface_extrude_span(parameters, number, sketch=sketch, edges=edges, target=target)
        normal = sketch.plane.z_dir
        direction = normal * distance
        if start:
            offset = cad.Location(normal * start)
            directed = tuple((key, edge.moved(offset), spline) for key, edge, spline in directed)
        pieces = tuple(_extrude_native_segment(edge, normal, distance, spline) for _, edge, spline in directed)
        end_seams = tuple((edge.end_point(), direction) for _, edge, _ in directed)
        axial_edges = tuple(edge for _, edge, _ in directed)
        if saved['closed']:
            polygon = axial_polygon_from_edges(axial_edges, direction)
        else:
            polygon = axial_open_chain_from_edges(axial_edges, direction, normal)
    ids = tuple(extrusion_span_id(key) for key, _, _ in directed)
    return sew_reviewed_extrusion_spans(pieces, end_seams, saved['closed'], ids, polygon, EXTRUDE_SURFACE_KIND)


def sew_reviewed_extrusion_spans(pieces, end_seams, closed, ids, polygon, operation):
    from UI.model.surface_body import SewnSurfaceBody

    seam_count = len(pieces) if closed else len(pieces) - 1
    sewing=BRepBuilderAPI_Sewing(_TOL,True,True,False,False)
    sewing.SetLocalTolerancesMode(False)
    for face in pieces:
        sewing.Add(face.wrapped)
    sewing.Perform()
    native=sewing.SewedShape()
    if (native.IsNull() or native.ShapeType()!=TopAbs_SHELL or native.Closed()
            or sewing.NbContigousEdges()!=seam_count or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise ValueError('The extruded spans did not form one exact open shell with the reviewed seams.')
    shell=cad.Shell(TopoDS.Shell_s(native))
    faces=tuple(shell.faces())
    if not shell.is_valid or shell.solids() or len(faces)!=len(pieces):
        raise ValueError('The surface extrusion did not preserve every exact span.')
    free,shared=[],[]
    for edge in shell.edges():
        if BRep_Tool.Tolerance_s(edge.wrapped)>1.e-6:
            raise ValueError('The extruded shell exceeds the exact seam tolerance.')
        owners=sum(edge in face.edges() for face in faces)
        if owners not in (1,2):
            raise ValueError('The extruded shell has an unexpected nonmanifold edge.')
        (free if owners==1 else shared).append(edge)
    if (len(free)!=4*len(pieces)-2*seam_count or len(shared)!=seam_count
            or any(sum(_same_seam(edge, point, direction) for edge in shared)!=1
                   for point, direction in end_seams[:seam_count])):
        raise ValueError('The extruded shell changed an original joint or free edge.')
    ordered=[]
    for piece in pieces:
        mapped=sewing.Modified(piece.wrapped) if sewing.IsModified(piece.wrapped) else piece.wrapped
        if mapped.IsNull() or mapped.ShapeType()!=TopAbs_FACE:
            raise ValueError('Could not recover an exact extruded face identity.')
        matches=[face for face in faces if face.wrapped.IsSame(mapped)]
        if len(matches)!=1 or any(matches[0].is_same(previous) for previous in ordered):
            raise ValueError('Could not recover an exact extruded face identity.')
        ordered.append(matches[0])
    return SewnSurfaceBody(shell, tuple(free), tuple(ordered), operation=operation,
                           region_face_ids=ids, axial_polygon=polygon)
