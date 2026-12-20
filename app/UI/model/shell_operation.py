"""Shell reviewed bodies while keeping every unselected solid unchanged."""

import math

import build123d as cad
from OCP.Standard import Standard_Failure
from OCP.StdFail import StdFail_NotDone

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.geometry_references import resolve_reference
from UI.model.transforms import apply_to_body, body_index_for_face

SHELL_JOINS = {'sharp': cad.Kind.INTERSECTION, 'rounded': cad.Kind.ARC}
SHELL_TARGETS = 'shell_targets'
MAX_SHELL_TARGETS = 12
MAX_SHELL_OPENINGS = 128


def shell_selection(shape, args, source_id, names):
    """Resolve modern body identities and the older opening-only format."""
    refs = args.get('faces')
    if refs is None:
        refs = [args['face']] if 'face' in args else []
    if not isinstance(refs, list) or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in refs):
        raise ValueError('Select opening faces on one solid body.')
    indices = [resolve_reference(ref, shape, source_id, body_names=names) for ref in refs]
    if 'target' in args:
        target = resolve_solid_body_reference(args['target'], shape.solids(), tuple(names or ()))
    elif indices:
        target = body_index_for_face(shape, indices[0])
    else:
        raise ValueError('Select an opening face or a body in the Browser.')
    if target is None:
        raise ValueError('The shell body is missing or ambiguous.')
    return target, list(dict.fromkeys(indices))


def shell_targets(shape, args, source_id, names):
    if SHELL_TARGETS not in args:
        return (shell_selection(shape, args, source_id, names),)
    rows = args[SHELL_TARGETS]
    if (set(args).intersection(('target', 'face', 'faces')) or not isinstance(rows, list)
            or not 1 <= len(rows) <= MAX_SHELL_TARGETS):
        raise ValueError('Select one to twelve distinct bodies for Shell.')
    result, targets = [], set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) not in ({'target', 'faces'}, {'target', 'faces', 'wall'}) or
                not isinstance(row['faces'], list) or len(row['faces']) > MAX_SHELL_OPENINGS):
            raise ValueError('Invalid shell body or opening selection.')
        if 'wall' in row and (not isinstance(row['wall'], dict) or set(row['wall']) != {'thickness', 'outside'}):
            raise ValueError('Enter valid independent shell thicknesses for this body.')
        index, openings = shell_selection(shape, row, source_id, names)
        if index in targets:
            raise ValueError('Select each body only once for Shell.')
        targets.add(index)
        result.append((index, openings))
    return tuple(result)


def _shell_solid(shape, body_index, face_indices, thickness, outside=0., *, join='sharp'):
    if not math.isfinite(thickness) or abs(thickness) <= 1.e-6:
        raise ValueError('Enter a positive shell thickness.')
    if not math.isfinite(outside) or outside < 0 or (outside and (thickness > 0 or outside <= 1.e-6)):
        raise ValueError('Enter positive inside and outside thicknesses.')
    if join not in SHELL_JOINS:
        raise ValueError('Choose Sharp Offset or Rounded Offset.')
    solids, faces = shape.solids(), shape.faces()
    if type(body_index) is not int or not 0 <= body_index < len(solids):
        raise ValueError('Select one solid body to shell.')
    target = solids[body_index]
    target_faces = target.faces()
    openings = []
    for i in dict.fromkeys(face_indices):
        if type(i) is not int or not 0 <= i < len(faces) or not any(f.is_same(faces[i]) for f in target_faces):
            raise ValueError('Opening faces must all belong to the same body.')
        openings.append(faces[i])
    if len(openings) == len(target_faces):
        raise ValueError('Leave at least one face on the body.')
    if not openings and len(target.shells()) != 1:
        raise ValueError('Choose a solid that does not already contain enclosed cavities.')

    def hollow(body):
        kind = SHELL_JOINS[join]
        try:
            result = body.hollow(openings, thickness, kind=kind)
            if outside:
                result = result.fuse(body.hollow(openings, outside, kind=kind))
            pieces = result.solids()
            if (len(pieces) != 1 or not pieces[0].is_valid or pieces[0].volume <= 1.e-9
                    or len(pieces[0].shells()) != (1 if openings else 2)):
                raise ValueError('The requested cavity did not produce valid walls.')
            enclosed = pieces[0]
            if thickness < 0 and not outside and body.volume - enclosed.volume <= 1.e-7:
                raise ValueError('No material was removed.')
            if not openings:
                # An inner shell must enclose actual nonzero volume, not be
                # a degenerate duplicate of the outer surface.
                volumes = sorted(abs(cad.Solid(shell).volume) for shell in enclosed.shells())
                if volumes[0] <= 1.e-9 or volumes[1] - volumes[0] <= 1.e-9:
                    raise ValueError('No enclosed cavity was formed.')
            return enclosed
        except (RuntimeError, ValueError, IndexError, Standard_Failure, StdFail_NotDone) as exc:
            raise ValueError('The shell does not fit this body. Try a smaller thickness or another offset type.') from exc

    return hollow(target)


def shell_body(shape, body_index, face_indices, thickness, outside=0., *, join='sharp'):
    updated = _shell_solid(shape, body_index, face_indices, thickness, outside, join=join)
    return apply_to_body(shape, body_index, lambda _: updated)


def shell_batch(shape, targets, thickness, outside=0., *, join='sharp', overrides=None):
    original = tuple(shape.solids())
    requested = tuple(targets)
    if not 1 <= len(requested) <= MAX_SHELL_TARGETS or len({index for index, _ in requested}) != len(requested):
        raise ValueError('Select one to twelve distinct bodies for Shell.')
    overrides = {} if overrides is None else overrides
    if not set(overrides).issubset({index for index, _ in requested}):
        raise ValueError('An independent shell thickness refers to a body outside the batch.')
    replacements = {}
    for index, faces in requested:
        # Resolve all openings against the same immutable input, so cap
        # disappearance on one body cannot change another body's face index.
        try:
            inner, outer = overrides.get(index, (thickness, outside))
            replacements[index] = _shell_solid(shape, index, faces, inner, outer, join=join)
        except ValueError as exc:
            detail = f'Body {index + 1}: {exc}' if type(index) is int and index >= 0 else str(exc)
            raise ValueError(detail) from exc
    result = cad.Part([replacements.get(i, body) for i, body in enumerate(original)])
    if not result.is_valid or len(result.solids()) != len(original):
        raise ValueError('Shell did not preserve the separate bodies.')
    return result


def rebuild_shell(shape, args, source_id, names, number):
    if shape is None or not hasattr(shape, 'solids') or not shape.solids():
        raise ValueError('Create a solid body before applying Shell.')
    targets = shell_targets(shape, args, source_id, names)
    thickness, outside = number(args['thickness']), number(args.get('outside', 0))
    join = args.get('join', 'rounded')
    if SHELL_TARGETS in args:
        overrides = {index: (number(row['wall']['thickness']), number(row['wall']['outside']))
                     for (index, _), row in zip(targets, args[SHELL_TARGETS], strict=True) if 'wall' in row}
        return shell_batch(shape, targets, thickness, outside, join=join, overrides=overrides)
    (target, openings), = targets
    return shell_body(shape, target, openings, thickness, outside, join=join)
