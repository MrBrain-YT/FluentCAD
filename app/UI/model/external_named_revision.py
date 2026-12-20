"""Resolve a named revision of one explicitly selected external source."""

from pathlib import Path

from UI.model.external_component import (
    _MAX_SOURCE_BYTES, revision_from_bytes, validated_selection,
)
from UI.model.named_project_versions import (
    ProjectVersion, _reviewed_file, list_named_versions, project_revision,
)


def named_external_versions(source, basename, assembly_path=None):
    """The graph never chooses a source path or follows a link to a folder."""
    selected = validated_selection(source, assembly_path)
    if selected.name != basename:
        raise ValueError('Choose the original source filename to see its named versions.')
    stamp = project_revision(selected)
    versions = list_named_versions(selected)
    if project_revision(selected) != stamp:
        raise ValueError('The source changed. Open its version history again.')
    return selected, stamp, versions


def read_named_external_revision(source, expected, version, source_identity):
    """Return exact bytes from a previously reviewed sidecar version only."""
    source = Path(source)
    if (not isinstance(version, ProjectVersion) or project_revision(source) != expected
            or version not in list_named_versions(source)):
        raise ValueError('The source or named version changed. Open its version history again.')
    with _reviewed_file(version.path, version.stamp) as stream:
        data = stream.read(_MAX_SOURCE_BYTES + 1)
        if not data or len(data) > _MAX_SOURCE_BYTES:
            raise ValueError('The named version exceeds the external source revision size limit.')
    if project_revision(source) != expected:
        raise ValueError('The source changed. Open its version history again.')
    result = revision_from_bytes(source.name, data)
    if result.source != source_identity:
        raise ValueError('The named version has different reviewed source bodies.')
    return result
