"""Join or cut one explicitly identified solid with a reviewed axial wall."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopoDS import TopoDS

from UI.model.body_visibility import resolve_solid_body_reference

AXIAL_WALL_BOOLEAN_ARCHIVE = 475
AXIAL_WALL_BOOLEAN_MODES = ('join', 'cut')


def axial_wall_operation(settings):
    fields = {'operation', 'target_body'} & settings.keys()
    if not fields:
        return 'new_body', None
    op, target = settings.get('operation'), settings.get('target_body')
    if (fields != {'operation', 'target_body'} or op not in AXIAL_WALL_BOOLEAN_MODES
            or not isinstance(target, str) or not 1 <= len(target) <= 4096 or not target.isprintable()
            or target != target.strip() or not settings.get('base_id')):
        raise ValueError('Choose one named solid for this shell wall operation.')
    return op, target


def _copy_solid(value):
    builder = BRepBuilderAPI_Copy(value.wrapped, True, False)
    if not builder.IsDone():
        raise ValueError('Could not copy the native shell wall Boolean inputs.')
    return cad.Solid(TopoDS.Solid_s(builder.Shape()))


def _solids(shapes):
    if shapes is None:
        return ()
    if isinstance(shapes, (list, tuple)):
        return tuple(solid for shape in shapes for solid in shape.solids())
    return tuple(shapes.solids())


def apply_axial_wall(tool, stock, names, settings):
    """Return the reviewed result with the original solid ordering."""
    from UI.model.solid_operations import combine_solid

    operation, name = axial_wall_operation(settings)
    if operation == 'new_body':
        return combine_solid(tool, operation, stock)
    if stock is None or not hasattr(stock, 'solids') or not stock.solids():
        raise ValueError('This shell wall operation requires the original target solid.')
    originals = tuple(stock.solids())
    index = resolve_solid_body_reference(name, originals, names)
    target = originals[index]
    a, b = _copy_solid(target), _copy_solid(tool)
    # The common and the Boolean use independent inputs so neither can
    # mutate graph occurrences or leave OCC metadata on the other operation.
    common = _solids(_copy_solid(target).intersect(_copy_solid(tool)))
    overlap = math.fsum(item.volume for item in common)
    test = max(1.e-9, target.volume * 1.e-11, tool.volume * 1.e-11)
    if not math.isfinite(overlap) or overlap <= test or any(not item.is_valid for item in common):
        raise ValueError('The wall must overlap the chosen solid with positive volume.')
    if operation == 'join':
        if tool.volume - overlap <= test:
            raise ValueError('The wall adds no material to the chosen solid.')
        result = _solids(a.fuse(b))
        expected = target.volume + tool.volume - overlap
    else:
        if target.volume - overlap <= test:
            raise ValueError('The wall would remove the entire chosen solid.')
        result = _solids(a.cut(b))
        expected = target.volume - overlap
    if len(result) != 1 or not result[0].is_valid or not math.isclose(result[0].volume, expected, rel_tol=3.e-7, abs_tol=test):
        raise ValueError('The wall operation must leave exactly one valid solid in the selected slot.')
    items = list(originals)
    items[index] = result[0]
    assembly = cad.Part(items)
    published = tuple(assembly.solids())
    if (not assembly.is_valid or len(published) != len(originals)
            or any(not previous.is_same(current) for j, (previous, current) in enumerate(zip(originals, published, strict=True))
                   if j != index)):
        raise ValueError('The wall operation did not preserve the other solids.')
    return assembly


def axial_wall_preview(edited, before, names, settings):
    operation, target = axial_wall_operation(settings)
    if operation == 'new_body':
        return edited.solids()[-1]
    originals = tuple(before.solids())
    index = resolve_solid_body_reference(target, originals, names)
    previous, current = originals[index], edited.solids()[index]
    first, second = (previous, current) if operation == 'cut' else (current, previous)
    changed = _solids(_copy_solid(first).cut(_copy_solid(second)))
    delta = first.volume - second.volume
    if (not changed or any(not s.is_valid for s in changed)
            or not math.isclose(math.fsum(s.volume for s in changed), delta, rel_tol=3.e-7, abs_tol=1.e-8)):
        raise ValueError('Could not review the changed volume of the shell wall.')
    return cad.Part(changed)
