"""Stable Boundary Fill cell identities from reviewed analytic sheet sides."""

from collections import Counter
from dataclasses import replace
import math

import build123d as cad

from UI.model.boundary_fill import MAX_CELLS, MAX_TOOL_SHEETS, boundary_cells
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES
from UI.model.split_body_mixed import SplitTool, _is_on_support, _round_classifier, _side, _toroidal_classifier


BOUNDARY_ANALYTIC_REVIEW = 'boundary_analytic_review'
BOUNDARY_ANALYTIC_VERSION = 289
MAX_ANALYTIC_TOOLS = 6


def _analytic_tools(sheets, cells):
    if not 1 <= len(sheets) <= MAX_ANALYTIC_TOOLS:
        raise ValueError(f'Choose one to {MAX_ANALYTIC_TOOLS} analytic sheet tools for stable side review.')
    if any(not isinstance(sheet, cad.Face) or not sheet.is_valid for sheet in sheets):
        raise ValueError('Stable sheet sides require individual native faces, not a joined shell.')
    # Classifier caps must sit beyond *all* candidate cells, including closed
    # cells outside the original solids. No viewport/render geometry enters.
    all_cells = cad.Part([cell.solid for cell in cells])
    tools = []
    for face in sheets:
        if face.geom_type == cad.GeomType.PLANE:
            tool = SplitTool(face, cad.Plane(face))
        elif face.geom_type in ROUND_SUPPORT_TYPES:
            tool = _round_classifier(face, all_cells, False)
        elif face.geom_type == cad.GeomType.TORUS:
            tool = _toroidal_classifier(face, False)
        else:
            raise ValueError('Stable sides require planar, cylindrical, conical, spherical or toroidal faces.')
        tools.append(tool)
    return tuple(tools), max(1.e-7, 1.e-9*all_cells.bounding_box().size.length)


def _records(cells):
    return [{'members': list(members), 'sides': list(sides), 'count': count}
            for (members, sides), count in sorted(Counter(cell.key for cell in cells).items())]


def boundary_cells_with_sides(solids, *, planes=(), sheets=()):
    """Use solid volume, not centroids, to label each side of each tool."""
    planes, sheets = tuple(planes), tuple(sheets)
    raw = boundary_cells(solids, planes=planes, sheets=sheets)
    tools, tolerance = _analytic_tools(sheets, raw)
    rows = []
    support_witnesses = [set() for _ in tools]
    for i, cell in enumerate(raw):
        sides = []
        for j, tool in enumerate(tools):
            try:
                side = 1 if _side(cell.solid, tool, tolerance) == 'p' else -1
            except ValueError as exc:
                raise ValueError(f'Cell {i+1}, sheet {j+1}: {exc}') from exc
            sides.append(side)
            if any(_is_on_support(face, tool, tolerance) for face in cell.solid.faces()):
                support_witnesses[j].add(side)
        rows.append(replace(cell, sides=(*cell.sides, *sides)))
    if any(not witnesses for witnesses in support_witnesses):
        raise ValueError('Every reviewed analytic sheet must bound at least one resulting cell.')
    result = tuple(rows)
    return result, {'marks': [tool.mark() for tool in tools], 'keys': _records(result)}


def _validated_marks(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_ANALYTIC_TOOLS:
        raise ValueError('Invalid reviewed Boundary Fill sheet directions.')
    for mark in values:
        if (not isinstance(mark, dict) or set(mark) != {'kind', 'direction'}
                or mark['kind'] not in ('plane', 'cone', 'sphere', 'cylinder', 'torus')):
            raise ValueError('Invalid reviewed Boundary Fill sheet direction.')
        direction = mark['direction']
        if mark['kind'] in ('plane', 'cone'):
            if (not isinstance(direction, list) or len(direction) != 3
                    or any(type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1.00000001 for x in direction)
                    or abs(math.hypot(*direction)-1.) > 1.e-8):
                raise ValueError('Invalid reviewed Boundary Fill sheet orientation.')
        elif direction is not None:
            raise ValueError('A closed round support must not carry a sided normal.')
    return values


def _validated_counts(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_CELLS:
        raise ValueError('Invalid reviewed Boundary Fill cell key counts.')
    normalized = []
    for row in values:
        if not isinstance(row, dict) or set(row) != {'members', 'sides', 'count'}:
            raise ValueError('Invalid reviewed Boundary Fill cell key.')
        members, sides, count = row['members'], row['sides'], row['count']
        if (not isinstance(members, list) or any(type(i) is not int or i < 0 for i in members)
                or members != sorted(set(members)) or not isinstance(sides, list) or not 1 <= len(sides) <= MAX_TOOL_SHEETS
                or any(type(sign) is not int or sign not in (-1, 1) for sign in sides)
                or type(count) is not int or not 1 <= count <= MAX_CELLS):
            raise ValueError('Invalid reviewed Boundary Fill cell key.')
        normalized.append((tuple(members), tuple(sides)))
    if normalized != sorted(set(normalized)) or sum(row['count'] for row in values) > MAX_CELLS:
        raise ValueError('Invalid ordered Boundary Fill cell key counts.')
    return values


def verify_boundary_analytic_review(saved, actual):
    if not isinstance(saved, dict) or set(saved) != {'marks', 'keys'}:
        raise ValueError('Invalid stored Boundary Fill analytic review.')
    prior = _validated_marks(saved['marks'])
    current = actual['marks']
    if len(prior) != len(current):
        raise ValueError('The analytic sheet list changed. Review the intended cells again.')
    for a,b in zip(prior, current, strict=True):
        if (a['kind'] != b['kind'] or a['direction'] is not None
                and cad.Vector(a['direction']).dot(cad.Vector(b['direction'])) <= 1.e-7):
            raise ValueError('A reviewed analytic sheet changed type or reversed its side. Find cells again.')
    if _validated_counts(saved['keys']) != actual['keys']:
        raise ValueError('The analytic side partition changed. Find cells and choose the intended cells again.')
