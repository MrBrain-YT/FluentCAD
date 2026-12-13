"""Exact bounded cells assembled by OpenCascade's non-destructive splitter."""
from dataclasses import dataclass
from math import isclose, isfinite
from itertools import combinations, product

import build123d as cad
import numpy as np
from OCP.BOPAlgo import BOPAlgo_MakerVolume, BOPAlgo_Splitter
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopoDS import TopoDS

from UI.model.body_visibility import describe_body, resolve_body_reference

BOUNDARY_FILL_KIND = 'boundary_fill'
MAX_TOOL_SOLIDS = 12
MAX_TOOL_SHEETS = 12
MAX_CELLS = 96
MIN_CELL_VOLUME = 1e-8


@dataclass(frozen=True)
class BoundaryCell:
    solid: cad.Solid
    members: tuple[int, ...]
    sides: tuple[int, ...]

    @property
    def key(self):
        return self.members, self.sides


def _corners(box):
    return [cad.Vector(*point) for point in product(*zip(box.min, box.max))]


def _plane_tool(plane, points):
    if not isinstance(plane, cad.Plane):
        raise ValueError('Choose a valid construction plane.')
    projected = [plane.to_local_coords(p) for p in points]
    xl, xh = min(p.X for p in projected), max(p.X for p in projected)
    yl, yh = min(p.Y for p in projected), max(p.Y for p in projected)
    margin = max(1., (xh - xl) * .05, (yh - yl) * .05)
    center = plane.from_local_coords(((xl + xh) / 2., (yl + yh) / 2., 0.))
    return cad.Face.make_rect(xh - xl + 2 * margin, yh - yl + 2 * margin,
                              plane=cad.Plane(center, x_dir=plane.x_dir, z_dir=plane.z_dir))


def _plane_intersections(planes):
    # All possible finite vertices of the unoriented plane arrangement.
    # Work in model world coordinates, not each plane's arbitrary origin.
    equations = [(np.array(tuple(p.z_dir.normalized())), p.z_dir.normalized().dot(p.origin))
                 for p in planes]
    points = []
    for triple in combinations(equations, 3):
        directions = np.array([normal for normal, _ in triple])
        if abs(np.linalg.det(directions)) <= 1e-9:
            continue
        point = np.linalg.solve(directions, [rhs for _, rhs in triple])
        if not np.all(np.isfinite(point)) or np.max(np.abs(point)) > 1e8:
            raise ValueError('The selected planes meet outside supported model bounds.')
        points.append(cad.Vector(*point))
    return points


def _closed_sheet_cells(tools):
    builder = BOPAlgo_MakerVolume()
    builder.SetNonDestructive(True)
    builder.SetIntersect(True)
    builder.SetAvoidInternalShapes(True)
    for tool in tools:
        builder.AddArgument(tool.wrapped)
    try:
        builder.Perform()
        if builder.HasErrors() or builder.Shape().IsNull():
            raise ValueError('The selected surfaces and work planes could not be combined into closed cells.')
        return tuple(cad.Compound(builder.Shape()).solids())
    except RuntimeError as exc:
        raise ValueError('OpenCascade could not build cells from the selected surfaces and planes.') from exc


def _history_solids(splitter, original):
    changed = tuple(splitter.Modified(original.wrapped))
    if not changed:
        return (original,)
    return tuple(solid for native in changed for solid in (
        (cad.Solid(TopoDS.Solid_s(native)),) if native.ShapeType() == TopAbs_SOLID
        else tuple(cad.Compound(native).solids())))


def _signed_side(solid, plane):
    signed = (solid.center() - plane.origin).dot(plane.z_dir)
    local = plane.to_local_coords(solid).bounding_box()
    if signed > 1e-8 and local.min.Z >= -1e-6:
        return 1
    if signed < -1e-8 and local.max.Z <= 1e-6:
        return -1
    raise ValueError('A cell could not be located uniquely on either side of a tool plane.')


def _volume_overlap(left, right):
    a, b = left.bounding_box(), right.bounding_box()
    if any(min(a1, b1) - max(a0, b0) <= 1e-8 for a0, a1, b0, b1 in zip(a.min, a.max, b.min, b.max)):
        return 0.
    common = BRepAlgoAPI_Common(left.wrapped, right.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Boundary Fill could not verify an external cell against the tool solids.')
    return cad.Compound(common.Shape()).volume


def _exterior_cells(originals, cutters):
    # The stock splitter cannot produce outside cells. A separate exact
    # volume builder detects closed regions formed between bodies by sheets.
    # Reject anything that partially occupies stock rather than duplicating
    # stock cells or accepting a region whose provenance is unresolved.
    outside = []
    for shape in _closed_sheet_cells((*originals, *cutters)):
        volume = shape.volume
        if not shape.is_valid or not isfinite(volume) or volume <= MIN_CELL_VOLUME:
            raise ValueError('Boundary Fill produced an invalid or degenerate cell.')
        overlaps = [_volume_overlap(shape, body) for body in originals]
        if all(v <= MIN_CELL_VOLUME for v in overlaps):
            outside.append(shape)
        elif not any(isclose(v, volume, rel_tol=5e-8, abs_tol=1e-7) for v in overlaps):
            raise ValueError('The selected sheets did not separate the external cell cleanly from the tool solids.')
    return tuple(outside)


def boundary_cells(tool_solids, *, planes=(), sheets=()):
    """Partition tool stock into non-overlapping native closed solid cells.

    All selected solids are arguments to one splitter, not pairwise boolean
    copies. Kernel history identifies which source volumes cover each cell.
    Infinite work planes are represented by finite exact planar faces covering
    the entire stock bounds. Sheets are actual bounded B-rep faces/shells.
    """
    originals, work_planes, sheets = tuple(tool_solids), tuple(planes), tuple(sheets)
    if len(originals) > MAX_TOOL_SOLIDS:
        raise ValueError(f'Use no more than {MAX_TOOL_SOLIDS} solid bodies as tools.')
    if not (originals or work_planes or sheets):
        raise ValueError('Choose valid solid bodies, surfaces or work planes as tools.')
    if len(work_planes) + len(sheets) > MAX_TOOL_SHEETS:
        raise ValueError(f'Use no more than {MAX_TOOL_SHEETS} plane and surface tools.')
    if any(not isinstance(solid, cad.Solid) or not solid.is_valid or not isfinite(solid.volume)
           or solid.volume <= MIN_CELL_VOLUME for solid in originals):
        raise ValueError('Every stock tool must be one valid closed solid.')
    if any(not isinstance(sheet, (cad.Face, cad.Shell)) or not sheet.is_valid for sheet in sheets):
        raise ValueError('Every surface tool must be a valid native face or shell.')
    if any(not isinstance(plane, cad.Plane) for plane in work_planes):
        raise ValueError('Choose valid construction planes.')
    points = [point for support in (*originals, *sheets) for point in _corners(support.bounding_box())]
    points.extend(_plane_intersections(work_planes))
    if not points:
        raise ValueError('The selected work planes do not enclose a solid cell.')
    plane_tools = tuple(_plane_tool(plane, points) for plane in work_planes)
    if len(originals) == 1 and not (plane_tools or sheets):
        return (BoundaryCell(originals[0], (0,), ()),)

    if not originals:
        splitter = None
        candidates = _closed_sheet_cells((*sheets, *plane_tools))
    else:
        splitter = BOPAlgo_Splitter()
        splitter.SetNonDestructive(True)
        for body in originals:
            splitter.AddArgument(body.wrapped)
        for tool in (*plane_tools, *sheets):
            splitter.AddTool(tool.wrapped)
        try:
            splitter.Perform()
            if splitter.HasErrors() or splitter.Shape().IsNull():
                raise ValueError('The selected tools did not form a closed solid partition.')
            candidates = tuple(cad.Compound(splitter.Shape()).solids())
        except RuntimeError as exc:
            raise ValueError('OpenCascade could not partition the selected tools.') from exc
    if not candidates or len(candidates) > MAX_CELLS:
        raise ValueError(f'Boundary Fill must produce between one and {MAX_CELLS} closed cells.')
    if any(not solid.is_valid or not isfinite(solid.volume)
           or solid.volume <= MIN_CELL_VOLUME for solid in candidates):
        raise ValueError('Boundary Fill produced an invalid or degenerate cell.')
    if any(c.is_same(other) for i, c in enumerate(candidates) for other in candidates[:i]):
        raise ValueError('Boundary Fill could not identify unique cells.')

    membership = [set() for _ in candidates]
    for tool_index, original in enumerate(originals):
        changed = _history_solids(splitter, original)
        covered = [i for i, cell in enumerate(candidates) if any(cell.is_same(other) for other in changed)]
        if not covered or not isclose(sum(candidates[i].volume for i in covered), original.volume,
                                     rel_tol=5e-8, abs_tol=1e-7):
            raise ValueError('Boundary Fill could not account for the original solid volume.')
        for i in covered:
            membership[i].add(tool_index)
    if originals and not all(membership):
        raise ValueError('A result cell could not be assigned to any selected solid tool.')

    output = [BoundaryCell(solid, tuple(sorted(members)), tuple(_signed_side(solid, plane) for plane in work_planes))
              for solid, members in zip(candidates, membership)]
    if originals and (sheets or len(plane_tools) >= 4):
        outside = _exterior_cells(originals, (*plane_tools, *sheets))
        if len(output) + len(outside) > MAX_CELLS:
            raise ValueError(f'Boundary Fill must produce no more than {MAX_CELLS} closed cells.')
        output.extend(BoundaryCell(solid, (), tuple(_signed_side(solid, plane) for plane in work_planes))
                      for solid in outside)
    return tuple(sorted(output, key=lambda cell: (tuple(cell.solid.bounding_box().center()), cell.members, cell.sides)))


def cell_records(cells, indices):
    """Record unambiguous membership/plane-side keys or exact ambiguous witnesses."""
    if not indices or len(set(indices)) != len(indices) or any(type(i) is not int or not 0 <= i < len(cells) for i in indices):
        raise ValueError('Select one or more distinct boundary cells.')
    records = []
    for i in sorted(indices):
        picked = cells[i]
        peers = [cell for cell in cells if cell.key == picked.key]
        record = {'members': list(picked.members), 'sides': list(picked.sides), 'multiplicity': len(peers)}
        if len(peers) > 1:
            body = describe_body(picked.solid)
            resolve_body_reference(body, [cell.solid for cell in peers])
            record['witness'] = body
        records.append(record)
    return records


def resolve_cells(cells, records):
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_CELLS:
        raise ValueError('Select one or more reviewed boundary cells.')
    output = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('Invalid Boundary Fill cell selection.')
        members, sides, count = record.get('members'), record.get('sides'), record.get('multiplicity')
        if (not isinstance(members, list) or any(type(x) is not int or x < 0 for x in members)
                or sorted(set(members)) != members or not isinstance(sides, list)
                or any(type(x) is not int or x not in (-1, 1) for x in sides)
                or type(count) is not int or not 1 <= count <= MAX_CELLS
                or set(record) != ({'members','sides','multiplicity'} | ({'witness'} if count > 1 else set()))):
            raise ValueError('Invalid Boundary Fill cell selection.')
        candidates = [i for i, cell in enumerate(cells) if cell.key == (tuple(members), tuple(sides))]
        if len(candidates) != count:
            raise ValueError('The Boundary Fill cells changed. Review and select the intended cells again.')
        if count == 1:
            picked = candidates[0]
        else:
            try:
                local = resolve_body_reference(record['witness'], [cells[i].solid for i in candidates])
            except ValueError as exc:
                raise ValueError('An ambiguous Boundary Fill cell changed. Review the intended cells again.') from exc
            picked = candidates[local]
        if picked in output:
            raise ValueError('The same Boundary Fill cell was selected more than once.')
        output.append(picked)
    return tuple(output)
