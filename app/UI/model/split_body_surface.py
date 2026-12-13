"""Finite and extended native surface tools for Split Body."""
import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.boundary_fill import boundary_cells
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.split_body import split_body
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody


def split_tool_geometry(tool, source, source_id, names, results):
    if not isinstance(tool, dict):
        raise ValueError('Select a native surface or solid face as the splitting tool.')
    if tool.get('kind') == 'face':
        index, face = resolve_operation_geometry(tool, source, source_id, names)
        return face
    if tool.get('kind') == 'surface' and set(tool) == {'kind', 'feature_id'}:
        identity = tool['feature_id']
        value = results.get(identity) if isinstance(identity, str) else None
        if isinstance(value, SurfaceBody):
            return value.face
        if isinstance(value, SewnSurfaceBody):
            return value.shell
    raise ValueError('The selected splitting surface is not available.')


def extended_cylinder_tool(face, original):
    surface = BRepAdaptor_Surface(face.wrapped)
    cylinder = surface.Cylinder()
    origin, axis = cylinder.Location(), cylinder.Axis().Direction()
    frame = cad.Plane(origin=(origin.X(), origin.Y(), origin.Z()), z_dir=(axis.X(), axis.Y(), axis.Z()))
    bounds = frame.to_local_coords(original).bounding_box()
    margin = max(1., bounds.size.Z * .10)
    bottom = frame.from_local_coords((0., 0., bounds.min.Z - margin))
    shell = cad.Solid.make_cylinder(cylinder.Radius(), bounds.size.Z + 2. * margin,
                                    plane=cad.Plane(origin=bottom, x_dir=frame.x_dir, z_dir=frame.z_dir))
    face, = [patch for patch in shell.faces() if patch.geom_type == cad.GeomType.CYLINDER]
    return face


def split_body_with_surface(shape, index, tool, *, extend=False):
    if type(extend) is not bool:
        raise ValueError('Choose whether to extend the splitting tool.')
    bodies = list(shape.solids())
    if type(index) is not int or not 0 <= index < len(bodies):
        raise ValueError('Select the body to split.')
    original = bodies[index]
    if extend:
        if isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.PLANE:
            return split_body(shape, index, cad.Plane(tool))
        if not isinstance(tool, cad.Face) or tool.geom_type != cad.GeomType.CYLINDER:
            raise ValueError('Extend Splitting Tool supports planar or cylindrical faces.')
        tool = extended_cylinder_tool(tool, original)
    if not isinstance(tool, (cad.Face, cad.Shell)) or not tool.is_valid:
        raise ValueError('Select a valid native splitting face or surface.')
    cells = boundary_cells([original], sheets=[tool])
    pieces = [cell.solid for cell in cells if cell.members == (0,)]
    if len(pieces) < 2:
        raise ValueError('The finite surface does not divide the selected body into closed solids.')
    bodies[index:index + 1] = pieces
    return cad.Part(bodies)
