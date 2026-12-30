"""Review an authored closed shared Form Box for an exact ordinary solid result."""
from io import BytesIO
from math import isclose, isfinite

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.Standard import Standard_Failure
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_FormatVersion, TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS, TopoDS_Shape

from UI.model.form_box import FORM_BOX_KIND, native_form_box_volume
from UI.model.form_shared_box import SHARED_VOLUME_CAGE, build_shared_form_box


FORM_BOX_SOLID_KIND = 'finish_form_box_solid'
FORM_BOX_SOLID_ARCHIVE = 873

_COPY_ERROR = 'The ordinary solid would change the original closed Form Box.'


def _native_record(solid):
    """Mesh-free native witness for curves, p-curves, surfaces and placements."""
    stream = BytesIO()
    BRepTools.Write_s(solid.wrapped, stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3)
    data = stream.getvalue()
    if not data:
        raise ValueError(_COPY_ERROR)
    return data


def _unique_shapes(shape):
    result = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, result)
    return tuple(result.FindKey(i) for i in range(1, result.Extent() + 1))


def _verify_closed_box(solid):
    if not isinstance(solid, cad.Solid) or not solid.is_valid:
        raise ValueError('The selected Form Box must be one valid closed solid.')
    shells = tuple(solid.shells())
    faces, edges, points = (tuple(collection()) for collection in (solid.faces, solid.edges, solid.vertices))
    if (len(shells) != 1 or not shells[0].wrapped.Closed()
            or (len(faces), len(edges), len(points)) != (6, 12, 8)
            or any(face.geom_type != cad.GeomType.BSPLINE or len(face.edges()) != 4
                   or face.inner_wires() for face in faces)):
        raise ValueError('The selected Form Box does not have its six original closed spline faces.')
    seams = [tuple(face.edges()) for face in faces]
    for edge in edges:
        if sum(item.is_same(edge) for row in seams for item in row) != 2:
            raise ValueError('A Form Box seam does not have exactly two incident faces.')
    for face in faces:
        tolerance = BRep_Tool.Tolerance_s(face.wrapped)
        if not isfinite(tolerance) or not 0. <= tolerance <= 5.e-6:
            raise ValueError('A Form Box face exceeds the native geometry tolerance.')
    for item in (*edges, *points):
        tolerance = BRep_Tool.Tolerance_s(item.wrapped)
        if not isfinite(tolerance) or not 0. <= tolerance <= 5.e-6:
            raise ValueError('A Form Box seam exceeds the native geometry tolerance.')
    volume = native_form_box_volume(solid)
    if not isfinite(volume) or volume <= 0.:
        raise ValueError('The Form Box must enclose positive volume with outward orientation.')
    return volume


def _restore_native_record(record):
    native = TopoDS_Shape()
    BRepTools.Read_s(native, BytesIO(record), BRep_Builder())
    if native.IsNull():
        raise ValueError(_COPY_ERROR)
    return cad.Solid(TopoDS.Solid_s(native))


def _copy_verified_box(original, source_volume, native_record):
    # OCCT's general Copy builder can discard seam continuity records. A
    # native, mesh-free write/read retains them and the oriented subshape table.
    result = _restore_native_record(native_record)
    copy_volume = _verify_closed_box(result)
    old, new = _unique_shapes(original.wrapped), _unique_shapes(result.wrapped)
    if len(old) != len(new) or any(candidate.IsPartner(source) for candidate in new for source in old):
        raise ValueError(_COPY_ERROR)
    if not isclose(copy_volume, source_volume, rel_tol=1.e-10, abs_tol=1.e-9) or _native_record(result) != native_record:
        raise ValueError(_COPY_ERROR)
    return result


def _review_source(source, stock, names, body_id):
    """Copy the exact authored box slot, never previous stock or a parallel replacement."""
    if (source is None or source.kind != FORM_BOX_KIND or source.suppressed
            or SHARED_VOLUME_CAGE not in source.parameters or stock is None):
        raise ValueError('Choose an active shared-cage Form Box for the ordinary solid.')
    original_names = tuple(names)
    original = tuple(stock.solids())
    if (body_id != f'body:{source.id}' or original_names.count(body_id) != 1
            or len(original) != len(original_names)):
        raise ValueError('Choose the body created by this Form Box, not earlier stock.')
    slot = original_names.index(body_id)
    body = original[slot]
    try:
        volume = _verify_closed_box(body)
        record = _native_record(body)
        authored = build_shared_form_box(source.parameters)
        # Graph stock embeds the solid in a Part, which can clear the fresh
        # solid's ownership flag. Align this flag only on the fresh witness.
        authored.wrapped.Free(body.wrapped.Free())
        if _native_record(authored) != record:
            raise ValueError('The selected solid no longer matches the original shared Form Box cage.')
        return original, slot, _copy_verified_box(body, volume, record)
    except Standard_Failure as error:
        raise ValueError(_COPY_ERROR) from error


def reviewed_form_box_solid(graph, source_id, body_id):
    """Provide an isolated native witness without changing Timeline or stock."""
    _, _, result = _review_source(graph.feature_step(source_id), graph.results.get(source_id),
                                  graph.body_names.get(source_id, ()), body_id)
    return result


def finish_form_box_stock(source, stock, body_names, args):
    """Replace only the active authored Form slot with its ordinary solid."""
    if (type(args) is not dict or set(args) != {'body_id'}
            or type(args['body_id']) is not str or not 1 <= len(args['body_id']) <= 133):
        raise ValueError('The ordinary Form Box solid requires only its original body identity.')
    previous, slot, finished = _review_source(source, stock, body_names, args['body_id'])
    expected = (*previous[:slot], finished, *previous[slot + 1:])
    result = cad.Part(list(expected))
    bodies = tuple(result.solids())
    if (len(bodies) != len(expected)
            or any(not current.is_same(verified) or current.wrapped.Orientation() != verified.wrapped.Orientation()
                   for current, verified in zip(bodies, expected, strict=True))
            or bodies[slot].wrapped.IsPartner(previous[slot].wrapped)):
        raise ValueError('Could not replace just the original Form Box without changing the other bodies.')
    return result, tuple(body_names)


def finish_new_shared_form(graph, form, *, result_name):
    """Stage both authored Form and ordinary stock result in one candidate."""
    from UI.model.direct_document_mode import direct_document_root
    from UI.model.feature_graph import Feature

    if (not isinstance(form, Feature) or form.kind != FORM_BOX_KIND or form.suppressed
            or SHARED_VOLUME_CAGE not in form.parameters or graph.feature_step(form.id) is not None
            or form.input_id != graph.latest_solid_id or direct_document_root(graph) is not None):
        raise ValueError('Finish Form requires a new shared-cage Form Box at the active parametric stock.')
    result = Feature.create(result_name, FORM_BOX_SOLID_KIND, {'body_id': f'body:{form.id}'}, form.id)
    candidate = graph.inserting(len(graph.features), [form, result])
    if (candidate.latest_solid_id != result.id or form.id not in candidate.results
            or any(key not in graph.blocked for key in candidate.blocked)):
        raise ValueError('The ordinary Form Box solid could not be prepared.')
    return candidate


def editable_form_box_stock_slot(graph, form_id, part):
    """Allow a proven ordinary result in place, not a later changed solid."""
    form = graph.feature_step(form_id)
    body_id = f'body:{form_id}'
    if form is None or form.kind != FORM_BOX_KIND or form.suppressed or part is None:
        raise ValueError('The original Form Box body is unavailable at the current Timeline step.')

    def named_body(feature_id, shape):
        names = tuple(graph.body_names.get(feature_id, ()))
        if shape is None or names.count(body_id) != 1:
            raise ValueError('The original Form Box body is unavailable at the current Timeline step.')
        solids = tuple(shape.solids())
        if len(solids) != len(names):
            raise ValueError('The original Form Box body is unavailable at the current Timeline step.')
        slot = names.index(body_id)
        return slot, solids[slot]

    current_id = graph.latest_solid_id
    if graph.latest_solid is not part:
        raise ValueError('The original Form Box body is unavailable at the current Timeline step.')
    slot, current = named_body(current_id, part)
    _, original = named_body(form_id, graph.results.get(form_id))
    if current.is_same(original):
        return slot
    # Finishing replaces the native owner, so the editable cage is no
    # longer selected by the source TShape. Its ordinary copy is allowed
    # only if it remains in the same live body slot without later edits.
    for step in reversed(graph.features):
        if (step.kind != FORM_BOX_SOLID_KIND or step.input_id != form_id or step.id not in graph.results
                or step.parameters != {'body_id': body_id} or step.suppressed):
            continue
        _, ordinary = named_body(step.id, graph.results[step.id])
        if (current.is_same(ordinary) and not ordinary.wrapped.IsPartner(original.wrapped)
                and _native_record(ordinary) == _native_record(original)):
            return slot
    raise ValueError('Roll the Timeline back before editing a Form Box changed by a later operation.')


def editable_source_of_finished_form(graph, finish_id, part):
    """Resolve the actual selected Timeline result back to its editable cage."""
    if graph is None:
        raise ValueError('The finished body no longer has its original editable form.')
    finish = graph.feature_step(finish_id)
    if (finish is None or finish.kind != FORM_BOX_SOLID_KIND or finish.suppressed
            or finish.id not in graph.results or not finish.input_id
            or finish.parameters != {'body_id': f'body:{finish.input_id}'}):
        raise ValueError('The finished body no longer has its original editable form.')
    slot = editable_form_box_stock_slot(graph, finish.input_id, part)
    body_id = finish.parameters['body_id']
    names = graph.body_names.get(finish.id, ())
    outputs = tuple(graph.results[finish.id].solids())
    if (len(names) != len(outputs) or names.count(body_id) != 1
            or not part.solids()[slot].is_same(outputs[names.index(body_id)])):
        raise ValueError('Roll the Timeline back before editing a Form Box changed by a later operation.')
    return finish.input_id
