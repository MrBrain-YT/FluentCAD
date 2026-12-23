"""Finite and extended native surface tools for Split Body."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.boundary_fill import boundary_cells
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.round_surface_support import extend_round_split_tool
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


def split_body_with_surface(shape, index, tool, *, extend=False, analytic_tool=False, toroidal_tool=False, generated_tool=False, spline_range_tool=False, holed_spline_tool=False, hinged_sheet_tool=False):
    from UI.model.generated_split_tool import (generated_split_supported,extend_generated_split_tool,
        spline_range_split_supported,extend_spline_range_split_tool)
    if type(spline_range_tool) is not bool or spline_range_tool and (not extend or analytic_tool or toroidal_tool or generated_tool or not spline_range_split_supported(tool)):
        raise ValueError('Spline Range Split Body needs one bounded native Bézier or B-spline face.')
    if (type(holed_spline_tool) is not bool or holed_spline_tool and
            (not extend or analytic_tool or toroidal_tool or generated_tool or spline_range_tool
             or not spline_range_split_supported(tool) or not tool.inner_wires())):
        raise ValueError('Holed spline Split Body needs an extended native spline face with retained openings.')
    if (type(hinged_sheet_tool) is not bool or hinged_sheet_tool and (
            not extend or any((analytic_tool, toroidal_tool, generated_tool, spline_range_tool, holed_spline_tool))
            or not isinstance(tool, cad.Shell))):
        raise ValueError('Choose an extended sewn planar sheet for hinge splitting.')
    if type(generated_tool) is not bool or generated_tool and (not extend or analytic_tool or toroidal_tool or not generated_split_supported(tool)):
        raise ValueError('Generated Split Body needs an extended native spline extrusion or revolution.')
    if (type(toroidal_tool) is not bool or toroidal_tool and (
            analytic_tool or not isinstance(tool, cad.Face) or tool.geom_type != cad.GeomType.TORUS)):
        raise ValueError('Toroidal Split Body needs one exact ring torus face.')
    if (type(analytic_tool) is not bool or analytic_tool and
            (not extend or not isinstance(tool, cad.Face) or tool.geom_type not in (cad.GeomType.CONE, cad.GeomType.SPHERE))):
        raise ValueError('Analytic extension requires a conical or spherical splitting face.')
    if type(extend) is not bool:
        raise ValueError('Choose whether to extend the splitting tool.')
    bodies = list(shape.solids())
    if type(index) is not int or not 0 <= index < len(bodies):
        raise ValueError('Select the body to split.')
    original = bodies[index]
    if hinged_sheet_tool:
        from UI.model.hinged_split_tool import extend_hinged_sheet
        tool = extend_hinged_sheet(tool, original)
    elif generated_tool:
        tool=extend_generated_split_tool(tool,original)
    elif spline_range_tool or holed_spline_tool:
        tool = extend_spline_range_split_tool(tool, preserve_holes=holed_spline_tool)
    elif toroidal_tool:
        from UI.model.toroidal_surface_tools import extend_toroidal_split_tool, toroidal_trim

        if extend:
            tool = extend_toroidal_split_tool(tool)
        else:
            toroidal_trim(tool)
    elif extend:
        if isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.PLANE:
            return split_body(shape, index, cad.Plane(tool))
        if analytic_tool:
            tool = extend_round_split_tool(tool, original)
        elif isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.CYLINDER:
            tool = extended_cylinder_tool(tool, original)
        else:
            raise ValueError('Extend Splitting Tool needs a supported planar, cylindrical, conical or spherical face.')
    if not isinstance(tool, (cad.Face, cad.Shell)) or not tool.is_valid:
        raise ValueError('Select a valid native splitting face or surface.')
    if generated_split_supported(tool) or spline_range_split_supported(tool):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
        a=BRepBuilderAPI_Copy(original.wrapped,True,False)
        b=BRepBuilderAPI_Copy(tool.wrapped,True,False)
        if not a.IsDone() or not b.IsDone():
            raise ValueError('Could not isolate the exact spline split stock and tool.')
        original=cad.Solid(a.Shape())
        tool=cad.Face(b.Shape())
    cells = boundary_cells([original], sheets=[tool])
    pieces = [cell.solid for cell in cells if cell.members == (0,)]
    if len(pieces) < 2:
        raise ValueError('The finite surface does not divide the selected body into closed solids.')
    if (any(not piece.is_valid or piece.volume <= 1.e-9 for piece in pieces)
            or not math.isclose(sum(piece.volume for piece in pieces), original.volume, rel_tol=5.e-8, abs_tol=1.e-7)):
        raise ValueError('The split did not preserve the reviewed original volume.')
    bodies[index:index + 1] = pieces
    return cad.Part(bodies)
