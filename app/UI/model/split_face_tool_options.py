"""Reviewed independent offset and extension of native Split Face cutters."""
import build123d as cad

from UI.model.boundary_fill_tool_options import (
    BOUNDARY_TOOL_OPTIONS, adjust_plane, adjust_sheet, extend_sheets, read_tool_options, tool_identity,
)
from UI.model.expressions import evaluate_expression

SPLIT_FACE_TOOL_OPTIONS_VERSION = 304


def validate_split_face_tools(tools):
    """Retain the original geometry identity separately from per-tool values."""
    adjusted, identity = [], []
    for tool in tools:
        if not isinstance(tool,dict):
            raise ValueError('Choose valid Split Face tools.')
        record = tool_identity(tool)
        if record in identity and (BOUNDARY_TOOL_OPTIONS in tool or any(
                other==record and enabled for other,enabled in adjusted)):
            raise ValueError('Select each adjusted Split Face tool only once.')
        if BOUNDARY_TOOL_OPTIONS in tool:
            read_tool_options(tool)
        identity.append(record)
        adjusted.append((record,BOUNDARY_TOOL_OPTIONS in tool))
    return tools


def prepare_split_face_tool(tool,geometry,bodies,number=None):
    if BOUNDARY_TOOL_OPTIONS not in tool:
        return geometry
    default = lambda value,dimension:evaluate_expression(value,{},expected=dimension)
    extend,offset = read_tool_options(tool,number or default)
    shape,curves = geometry
    if curves is not None:
        raise ValueError('Sketches and solid edges keep their original projection settings.')
    if isinstance(shape,cad.Plane):
        return adjust_plane(shape,offset),None
    sheet = adjust_sheet(shape,extend,offset)
    expanded, = extend_sheets(bodies,(),((sheet,extend),))
    return expanded,None


def _native_section(face,cutter):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section

    section = BRepAlgoAPI_Section(face.wrapped,cutter.wrapped,False)
    section.SetNonDestructive(True)
    section.Approximation(False)
    section.Build()
    if not section.IsDone() or section.Shape().IsNull():
        raise ValueError('Could not verify an adjusted cutter intersection with the selected face.')
    return tuple(cad.Compound(section.Shape()).edges())


def _shared_length(left,right):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.TopTools import TopTools_ListOfShape

    aa,bb = left.bounding_box(),right.bounding_box()
    if any(max(l0,r0)>min(l1,r1)+1.e-6 for l0,l1,r0,r1 in zip(aa.min,aa.max,bb.min,bb.max,strict=True)):
        return 0.
    arguments,tools = TopTools_ListOfShape(),TopTools_ListOfShape()
    arguments.Append(left.wrapped)
    tools.Append(right.wrapped)
    common = BRepAlgoAPI_Common()
    common.SetArguments(arguments)
    common.SetTools(tools)
    common.SetNonDestructive(True)
    common.Build()
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not identify the exact new seam from an adjusted Split Face cutter.')
    return sum(edge.length for edge in cad.Compound(common.Shape()).edges())


def prove_adjusted_seams(original,adjusted,internals):
    """An adjusted tool must produce its own dividing seam on each target.

    Track true finite native edge intersections. A tangent point, a section
    along an old perimeter, or a duplicate authored tool must not be hidden
    by an unrelated cutter that happens to split the same face.
    """
    if not adjusted:
        return
    tolerance = max(1.e-7,1.e-9*original.bounding_box().size.length)
    seam_lengths = tuple(edge.length for edge in internals)
    footprints = []
    for cutter in adjusted:
        section = _native_section(original,cutter)
        used = []
        for i,edge in enumerate(internals):
            if seam_lengths[i]<=tolerance:
                continue
            length = min(seam_lengths[i],sum(_shared_length(edge,witness) for witness in section))
            if length>tolerance:
                used.append((i,length))
        if not used:
            raise ValueError('An adjusted splitting tool did not create an interior seam on the selected face.')
        footprints.append(dict(used))
    for i, footprint in enumerate(footprints):
        for other in footprints[:i]:
            if (footprint.keys()==other.keys()
                    and all(abs(length-other[index])<=tolerance for index,length in footprint.items())):
                raise ValueError('Two adjusted splitting tools would create the same reviewed seam.')
