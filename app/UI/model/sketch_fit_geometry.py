"""Shared local curve evaluation and transforms for edited fit-point splines."""
import numpy as np

from UI.model.constraints import fit_spline


def has_edited_fit_geometry(entity):
    """The basic constraint/slot evaluator cannot reconstruct these variants."""
    return entity.get('type') == 'fit_spline' and any(
        field in entity for field in ('fit_parameters', 'fit_end_tangents', 'fit_closed',
                                     'fit_interior_tangents', 'fit_curvatures', 'fit_period', 'fit_periodic_tangents', 'fit_periodic_curvatures'))


def local_fit_curve(points, entity):
    """Evaluate the same local spline used by the native planar topology."""
    from UI.model.sketch_fit_curvature import fitted_curvature_slots
    from UI.model.sketch_fit_interior import fitted_tangent_slots
    from UI.model.spline_tangent_basis import curve_with_interior_derivatives

    base = fit_spline(points, entity.get('fit_parameters'), entity.get('fit_end_tangents'),
                      closed=entity.get('fit_closed', False), period=entity.get('fit_period'))
    if 'fit_periodic_tangents' in entity or 'fit_periodic_curvatures' in entity:
        from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
        from UI.model.sketch_fit_periodic_curvature import periodic_curvature_slots
        from UI.model.sketch_fit_periodic_tangent import periodic_tangent_slots

        periodic = (periodic_tangent_slots(entity['fit_periodic_tangents'], len(points), 2)
                    if 'fit_periodic_tangents' in entity else ())
        periodic_curvature = (periodic_curvature_slots(entity['fit_periodic_curvatures'], len(points))
                              if 'fit_periodic_curvatures' in entity else ())
        return curve_with_periodic_derivatives(base, periodic, periodic_curvature)
    tangents = fitted_tangent_slots(entity['fit_interior_tangents'], len(points), 2) if 'fit_interior_tangents' in entity else ()
    curvatures = fitted_curvature_slots(entity['fit_curvatures'], len(points)) if 'fit_curvatures' in entity else ()
    return curve_with_interior_derivatives(base, tangents, curvatures)


def transform_fit_geometry(entity, names, *, angle=0., factor=1.):
    """Transform authored derivatives when all fit points undergo a similarity."""
    if not has_edited_fit_geometry(entity) or not all(name in names for name in entity.get('points', ())):
        return
    if angle or factor != 1.:
        theta = np.radians(angle)
        cosine, sine = np.cos(theta), np.sin(theta)
        rotation = np.asarray([[cosine, -sine], [sine, cosine]])
        for key in ('fit_end_tangents', 'fit_interior_tangents', 'fit_periodic_tangents'):
            if key in entity:
                entity[key] = [None if value is None else (factor * (rotation @ value)).tolist()
                               for value in entity[key]]
    if factor != 1.:
        for key in ('fit_curvatures', 'fit_periodic_curvatures'):
            if key in entity:
                entity[key] = [None if value is None else value / factor for value in entity[key]]


MIXED_FIT_HANDLES_ARCHIVE = 326


def has_mixed_fit_handles(records):
    # Detect the newly supported combination in one entity, not across entities.
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get('features'), list):
            continue
        for row in record['features']:
            if not isinstance(row, dict) or row.get('kind') != 'planar_sketch':
                continue
            args = row.get('parameters')
            if not isinstance(args, dict) or not isinstance(args.get('entities'), list):
                continue
            if any(isinstance(entity, dict) and entity.get('type') == 'fit_spline'
                   and 'fit_end_tangents' in entity
                   and ('fit_interior_tangents' in entity or 'fit_curvatures' in entity)
                   for entity in args['entities']):
                return True
    return False
