"""Locally remembered external source files; never serialize a path in a model."""
import os
from pathlib import Path

from UI.model.external_component import _REMOTE_NAMES, _SHA, _is_name, validated_selection


_GROUP = 'externalSourceLocations'
_PATH_LIMIT = 4096


def external_source_location_key(args):
    source, basename = args.get('source'), args.get('basename')
    if not isinstance(source, str) or _SHA.fullmatch(source) is None or not _is_name(basename):
        return None
    return f'{_GROUP}/{source}'


def remembered_external_source(settings, args):
    """Consult local settings only; do not touch the remembered path."""
    key = external_source_location_key(args)
    if settings is None or key is None:
        return None
    raw = settings.value(key, '', type=str)
    if (not isinstance(raw, str) or not 1 <= len(raw) <= _PATH_LIMIT
            or '\x00' in raw or raw.startswith(_REMOTE_NAMES)):
        return None
    path = Path(raw)
    if not path.is_absolute() or path.name != args['basename']:
        return None
    return path


def review_remembered_source(settings, args, parent_path=None):
    """After an explicit refresh, require the same canonical local location."""
    stored = remembered_external_source(settings, args)
    if stored is None:
        raise ValueError('Remember a verified local source file first.')
    try:
        resolved = validated_selection(stored, parent_path)
    except (OSError, ValueError, RuntimeError) as error:
        raise ValueError('The remembered source is unavailable. Select its local file again.') from error
    if os.path.normcase(os.fspath(resolved)) != os.path.normcase(os.fspath(stored)):
        raise ValueError('The remembered source location changed. Select its local file again.')
    return resolved
