"""Reviewed Sweep targets, independent of temporary viewport visibility."""
SCOPE = 'sweep_body_scope'
BOOL_OPERATIONS = ('cut', 'intersect')


def available_sweep_targets(base, names, hidden=()):
    if base is None or not hasattr(base, 'solids'):
        return ()
    names = tuple(names or ())
    if len(names) != len(base.solids()):
        return ()
    hidden = set(hidden)
    return tuple(identity for identity in names
                 if isinstance(identity, str) and identity and names.count(identity) == 1 and identity not in hidden)


def sweep_scope_indices(record, operation, base, names, *, label='Sweep'):
    if (operation not in BOOL_OPERATIONS or not isinstance(record, dict)
            or set(record) != {'mode', 'bodies'} or record.get('mode') not in ('auto', 'keep')):
        raise ValueError(f'The reviewed body scope does not match the {label} operation.')
    ids = record['bodies']
    if (not isinstance(ids, list) or not ids or any(not isinstance(key, str) or not key for key in ids)
            or len(ids) != len(set(ids))):
        raise ValueError(f'Select one or more distinct bodies for the {label}.')
    available = available_sweep_targets(base, names)
    if any(key not in available for key in ids):
        raise ValueError(f'A reviewed {label} body is missing or ambiguous. Review the affected bodies again.')
    return tuple(names.index(identity) for identity in ids)
