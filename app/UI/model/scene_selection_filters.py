"""Scene selection filter preferences, including migration of old mixed datum filters."""

DEFAULT_SCENE_FILTERS = frozenset({
    'profile', 'plane', 'curve', 'point', 'vertex', 'edge', 'face', 'constraint', 'text', 'work_geometry',
})
WORK_GEOMETRY_TYPES = frozenset({'plane', 'axis', 'point'})
KNOWN_SCENE_FILTERS = DEFAULT_SCENE_FILTERS | {'body'}
WORK_MASK_KEY = 'selection/work_geometry_mask'
FILTERS_KEY = 'selection/types'
_LEGACY_WORK_FILTERS = {'plane': 'plane', 'axis': 'curve', 'point': 'point'}


def load_scene_filter_state(settings):
    stored = settings.value(FILTERS_KEY, None)
    normalized = {key for key in stored if isinstance(key, str)} if isinstance(stored, (list, tuple)) else None
    if settings.contains(WORK_MASK_KEY):
        # The mask marker distinguishes an explicitly empty new filter set from
        # older settings that never saved filters at all.
        filters = (normalized or set()).intersection(KNOWN_SCENE_FILTERS)
        saved_mask = settings.value(WORK_MASK_KEY, '', type=str)
        work_types = WORK_GEOMETRY_TYPES.intersection(saved_mask.split(','))
        if not work_types:
            filters.discard('work_geometry')
        elif 'work_geometry' not in filters:
            work_types = frozenset()
        return filters, work_types
    if normalized is None:
        return set(DEFAULT_SCENE_FILTERS), WORK_GEOMETRY_TYPES

    filters = normalized.intersection(KNOWN_SCENE_FILTERS - {'work_geometry'})
    if not settings.contains('selection/constraint_filter'):
        filters.add('constraint')
    if not settings.contains('selection/text_filter') and 'curve' in filters:
        filters.add('text')
    work_types = frozenset(kind for kind, prior in _LEGACY_WORK_FILTERS.items() if prior in filters)
    if work_types:
        filters.add('work_geometry')
    return filters, work_types


def save_scene_filter_state(settings, filters, work_types):
    settings.setValue(FILTERS_KEY, sorted(filters))
    settings.setValue(WORK_MASK_KEY, ','.join(sorted(work_types)))
    settings.setValue('selection/constraint_filter', 'constraint' in filters)
    settings.setValue('selection/text_filter', 'text' in filters)
