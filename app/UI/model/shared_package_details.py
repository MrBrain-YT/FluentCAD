"""Read the reviewed shared archive and native root metadata without extraction."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from UI.model.named_project_versions import _reviewed_file
from UI.model.portable_project import Pin, _read_package, _references
from UI.model.project_file_details import ProjectFileDetails, _project_description
from UI.model.shared_package_receive import review_shared_archive


@dataclass(frozen=True)
class SharedPackageDetails:
    root: Pin
    root_details: ProjectFileDetails
    declared_sources: tuple[Pin, ...]
    root_size: int
    declared_source_bytes: int


def shared_package_details(shared, path):
    review = review_shared_archive(shared, path)
    with _reviewed_file(review.package, review.stamp) as source, _read_package(source) as (archive, root, pins):
        if root.name != review.project or pins != review.pins:
            raise ValueError('The package changed. Review it again.')
        root_bytes = archive.read(f'project/{root.name}')
        if sha256(root_bytes).hexdigest() != root.digest or _references(root_bytes) != pins:
            raise ValueError('The project digest or pinned revisions do not match the package.')
        project = ProjectFileDetails(Path(path), review.stamp, *_project_description(BytesIO(root_bytes)), None)
        source_bytes = sum(archive.getinfo(pin.entry).file_size for pin in pins)
        if not shared.unchanged():
            raise ValueError('The shared package changed. Review the package again.')
    return SharedPackageDetails(root, project, pins, len(root_bytes), source_bytes)
