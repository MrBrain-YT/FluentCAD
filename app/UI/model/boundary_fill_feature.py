"""Resolve persistent Boundary Fill tools and revalidate the reviewed cells."""
import build123d as cad

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.boundary_fill import MAX_TOOL_SOLIDS, MAX_TOOL_SHEETS, boundary_cells, resolve_cells
from UI.model.boundary_fill_analytic import (
    BOUNDARY_ANALYTIC_REVIEW, boundary_cells_with_sides, verify_boundary_analytic_review,
)
from UI.model.boundary_fill_result import apply_boundary_fill
from UI.model.boundary_fill_groups import BOUNDARY_FILL_GROUPS, apply_boundary_groups, load_boundary_groups
from UI.model.boundary_fill_tool_options import (
    adjust_plane, adjust_sheet, extend_sheets, read_tool_options, tool_identity,
)
from UI.model.geometry_references import resolve_reference
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

ORIGIN_PLANES = {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ}


def tool_records(parameters):
    tools = parameters.get('boundary_tools')
    if not isinstance(tools, list) or not 1 <= len(tools) <= MAX_TOOL_SOLIDS + MAX_TOOL_SHEETS:
        raise ValueError('Select valid Boundary Fill tools.')
    for tool in tools:
        if not isinstance(tool, dict):
            raise ValueError('Invalid Boundary Fill tool.')
        kind = tool.get('kind')
        fields = set(tool_identity(tool))
        read_tool_options(tool)
        if kind in ('plane', 'surface') and fields == {'kind', 'feature_id'}:
            if not isinstance(tool['feature_id'], str) or not tool['feature_id']:
                raise ValueError('Invalid Boundary Fill plane or surface.')
        elif kind == 'plane' and fields == {'kind', 'origin'}:
            if not isinstance(tool['origin'], str) or tool['origin'] not in ORIGIN_PLANES:
                raise ValueError('Choose an XY, XZ or YZ work plane.')
        elif kind in ('body', 'face') and fields == {'kind', 'reference'}:
            if kind == 'face' and (not isinstance(tool['reference'], dict) or tool['reference'].get('kind') != 'face'):
                raise ValueError('Choose a referenced solid face as a splitting tool.')
        else:
            raise ValueError('Invalid Boundary Fill tool type.')
    return tools


def boundary_tool_dependencies(parameters):
    tools = parameters.get('boundary_tools')
    if not isinstance(tools, list):
        return ()
    return tuple(tool['feature_id'] for tool in tools if isinstance(tool, dict)
                 and tool.get('kind') in ('plane','surface') and isinstance(tool.get('feature_id'), str))


def _input_bodies(source):
    return tuple(source.solids()) if source is not None and hasattr(source, 'solids') else ()


def boundary_tools(parameters, source, source_id, names, results, number=None):
    bodies = _input_bodies(source)
    chosen_indices, surfaces, plans = [], [], []
    seen = set()
    for tool in tool_records(parameters):
        kind = tool['kind']
        extend, offset = read_tool_options(tool, number)
        if isinstance(offset, str):
            raise ValueError('Boundary Fill needs document parameters to evaluate a tool offset.')
        identity = tool.get('feature_id') or tool.get('origin')
        if kind == 'body':
            identity = resolve_solid_body_reference(tool['reference'], bodies, names)
            chosen_indices.append(identity)
        elif kind == 'face':
            identity = resolve_reference(tool['reference'], source, source_id, body_names=names) if bodies else None
            if identity is None:
                raise ValueError('The selected splitting face is unavailable.')
            surfaces.append((adjust_sheet(source.faces()[identity], extend, offset), extend))
        elif kind == 'plane':
            plane = ORIGIN_PLANES[tool['origin']] if 'origin' in tool else results.get(identity)
            if not isinstance(plane, cad.Plane):
                raise ValueError('A Boundary Fill work plane is unavailable.')
            plans.append(adjust_plane(plane, offset))
        else:
            item = results.get(identity)
            if isinstance(item, SurfaceBody):
                surfaces.append((adjust_sheet(item.face, extend, offset), extend))
            elif isinstance(item, SewnSurfaceBody):
                surfaces.append((adjust_sheet(item.shell, extend, offset), extend))
            else:
                raise ValueError('A Boundary Fill surface is unavailable.')
        record = kind, identity
        if record in seen:
            raise ValueError('The same Boundary Fill tool was selected more than once.')
        seen.add(record)
    solid_tools = tuple(bodies[i] for i in chosen_indices)
    return solid_tools, tuple(plans), extend_sheets(solid_tools, plans, surfaces), tuple(chosen_indices)


def boundary_targets(parameters, source, names):
    bodies = _input_bodies(source)
    refs = parameters.get('boundary_targets', [])
    if not isinstance(refs, list):
        raise ValueError('Select valid target bodies.')
    return tuple(resolve_solid_body_reference(ref, bodies, names) for ref in refs)


def rebuild_boundary_fill(source, parameters, source_id, names, results, number=None):
    solids, planes, surfaces, tool_indices = boundary_tools(parameters, source, source_id, names, results, number)
    if BOUNDARY_ANALYTIC_REVIEW in parameters:
        cells, signature = boundary_cells_with_sides(solids, planes=planes, sheets=surfaces)
        verify_boundary_analytic_review(parameters[BOUNDARY_ANALYTIC_REVIEW], signature)
    else:
        cells = boundary_cells(solids, planes=planes, sheets=surfaces)
    if BOUNDARY_FILL_GROUPS in parameters:
        if set(parameters).intersection({'boundary_cells','boundary_targets','operation'}):
            raise ValueError('Grouped Boundary Fill does not include a separate default action.')
        actions = load_boundary_groups(source,names,cells,parameters[BOUNDARY_FILL_GROUPS])
        return apply_boundary_groups(source,cells,actions,solid_tools=tool_indices,
                                     keep_tools=parameters.get('keep_tools',True))
    selected = resolve_cells(cells, parameters.get('boundary_cells'))
    return apply_boundary_fill(source, cells, selected, parameters.get('operation', 'new_body'),
                               targets=boundary_targets(parameters, source, names), solid_tools=tool_indices,
                               keep_tools=parameters.get('keep_tools', True))
