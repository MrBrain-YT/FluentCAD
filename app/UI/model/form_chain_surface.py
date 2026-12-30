"""Publish an ordinary exact face of an already finished, checked Form chain."""

from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.form_plane_output import copy_exact_form_face


FORM_CHAIN_SURFACE_KIND = 'copy_form_chain_chart'
FORM_CHAIN_SURFACE_ARCHIVE = 867


def chain_chart_identity(args):
    if (not isinstance(args, dict) or set(args) != {'source_face_id'}
            or not isinstance(key := args['source_face_id'], str) or not 1 <= len(key) <= 128):
        raise ValueError('Choose one original chart identity of the finished Form chain.')
    return key


def copy_chain_chart(checked, member):
    """Copy the exact native face selected by authored ID, not explorer order."""
    from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

    if (type(checked) is not SewnSurfaceBody or checked.operation != FORM_BRIDGE_CHAIN_KIND
            or checked.source_ids.count(member) != 1):
        raise ValueError('The selected original chart is no longer in this Form chain.')
    original = checked.source_faces[checked.source_ids.index(member)]
    face = copy_exact_form_face(
        original, copy_error='Could not copy the native Form chain chart.',
        match_error='The ordinary surface would change the native Form chain chart.')
    source_sides, copied_sides = _chart_boundary_edges(original), _chart_boundary_edges(face)
    for side, source_edge in source_sides.items():
        new = copied_sides[side]
        if (new.wrapped.IsPartner(source_edge.wrapped)
                or new.geom_type != source_edge.geom_type
                or abs(new.length - source_edge.length) > 1.e-9):
            raise ValueError('The ordinary surface would change the native Form chain chart.')
    return SurfaceBody(face, FORM_CHAIN_SURFACE_KIND)


FORM_CHAIN_SHELL_KIND = 'copy_form_chain_shell'
FORM_CHAIN_SHELL_ARCHIVE = 870
_SHELL_COPY_ERROR = 'The ordinary shell would change the original Form chain topology.'


def chain_shell_route(args):
    """Pin the complete reviewed route; a different valid route is not a substitute."""
    if (not isinstance(args, dict) or set(args) != {'source_face_ids'}
            or not isinstance(route := args['source_face_ids'], list)
            or len(route) not in (5, 7, 9)
            or any(not isinstance(member, str) or not 1 <= len(member) <= 128 for member in route)
            or len(set(route)) != len(route)):
        raise ValueError('Choose the complete ordered set of original Form chain charts.')
    return tuple(route)


def copy_chain_shell(checked, axis, route):
    """Deep-copy the connected native shell and independently reprove each seam."""
    import build123d as cad
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.Standard import Standard_Failure
    from OCP.TopoDS import TopoDS

    from UI.model.form_bridge_quilt import _checked_shell
    from UI.model.surface_body import SewnSurfaceBody

    if (type(checked) is not SewnSurfaceBody or checked.operation != FORM_BRIDGE_CHAIN_KIND
            or not isinstance(checked.shell, cad.Shell) or checked.source_ids != route):
        raise ValueError('The finished Form chain no longer has the saved complete chart route.')
    if axis not in ('u', 'v'):
        raise ValueError('Choose the original Form chain seam direction.')
    try:
        builder = BRepBuilderAPI_Copy(checked.shell.wrapped, True, False)
        if not builder.IsDone() or builder.Shape().IsNull():
            raise ValueError(_SHELL_COPY_ERROR)
        shell = cad.Shell(TopoDS.Shell_s(builder.Shape()))
        verified = _checked_shell(shell, checked.source_faces, axis, route, operation=FORM_CHAIN_SHELL_KIND)
        for previous, current in zip(checked.source_faces, verified.source_faces, strict=True):
            if (not builder.ModifiedShape(previous.wrapped).IsSame(current.wrapped)
                    or current.wrapped.IsPartner(previous.wrapped)
                    or BRep_Tool.Tolerance_s(previous.wrapped) != BRep_Tool.Tolerance_s(current.wrapped)):
                raise ValueError(_SHELL_COPY_ERROR)
            old_sides, new_sides = _chart_boundary_edges(previous), _chart_boundary_edges(current)
            for key, old in old_sides.items():
                new = new_sides[key]
                if (not builder.ModifiedShape(old.wrapped).IsSame(new.wrapped)
                        or new.wrapped.IsPartner(old.wrapped)
                        or BRep_Tool.Tolerance_s(new.wrapped) != BRep_Tool.Tolerance_s(old.wrapped)):
                    raise ValueError(_SHELL_COPY_ERROR)
        new_vertices = tuple(vertex.wrapped for vertex in shell.vertices())
        old_vertices = tuple(vertex.wrapped for vertex in checked.shell.vertices())
        if len(new_vertices) != len(old_vertices):
            raise ValueError(_SHELL_COPY_ERROR)
        for vertex in old_vertices:
            image = builder.ModifiedShape(vertex)
            if (sum(image.IsSame(new) for new in new_vertices) != 1
                    or any(vertex.IsPartner(new) for new in new_vertices)):
                raise ValueError(_SHELL_COPY_ERROR)
        return verified
    except Standard_Failure as error:
        raise ValueError(_SHELL_COPY_ERROR) from error
