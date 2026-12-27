"""Review and retain an independent local copy of a shared native project."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import stat
import re
from tempfile import TemporaryDirectory

from UI.model.named_project_versions import _identity
from UI.model.portable_project import (
    MAX_PACKAGE_BYTES, MAX_PIN_BYTES, MAX_PROJECT_BYTES, PACKAGE_SUFFIX, ExportReview, ImportReview, Pin,
    _read_local, _references, _references_in_manifest, _safe_basename, export_package, review_import, unpack_package,
)
from UI.model.shared_project_folder import MAX_LIST, SharedImport, SharedProjectFolder, _load, publish_shared_copy
from UI.model.snapshot import _snapshot_archive, load_snapshot


_OFFLINE_REVIEW_STALE = 'The shared project or local folder changed. Review the offline copy again.'
_RECALL_ATTRIBUTES = (getattr(stat, 'FILE_ATTRIBUTE_OFFLINE', 0x1000)
                      | getattr(stat, 'FILE_ATTRIBUTE_RECALL_ON_OPEN', 0x40000)
                      | getattr(stat, 'FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS', 0x400000))


_BUNDLE = re.compile(r'FluentCAD-[a-z0-9_]{8}', re.ASCII)
_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
_BAD_BUNDLE = 'Choose a single project from an extracted portable package.'
_BAD_REVISION = 'The offline package has a missing or changed pinned revision.'
_BUNDLE_CHANGED = 'The offline package changed while opening. Open it again.'
_IMPORT_CHANGED = 'The package, offline folder or active project changed. Review the import again.'
_LOCAL_ARCHIVE = 'Choose a resident local package outside the shared folder.'
_EXPORT_CHANGED = 'The offline project or its pinned revisions changed. Review the export again.'
_OFFLINE_DESTINATION = 'Choose a new package filename directly in the offline folder.'
_PACKAGE_EXISTS = 'The package file already exists. Choose a new filename.'


def _recovery_references(data):
    with _snapshot_archive(BytesIO(data)) as (manifest, _, _):
        return _references_in_manifest(manifest)


def _directory_stamp(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & (
            _RECALL_ATTRIBUTES | _REPARSE):
        raise ValueError(_BAD_BUNDLE)
    return _identity(info)


@dataclass(frozen=True)
class OfflineProjectReview:
    origin: SharedProjectFolder
    revision: SharedImport


@dataclass(frozen=True)
class OfflineExport:
    workspace: 'OfflineWorkspace'
    revision: ExportReview
    directories: tuple[tuple[Path, tuple], ...]
    sources: tuple[tuple[Pin, Path, tuple], ...]


@dataclass(frozen=True)
class OfflinePinnedSource:
    review: OfflineExport
    pin: Pin
    data: bytes

    def snapshot(self):
        return _load(self.data)


def _resident_source(source, info=None):
    if info is None:
        info = source.lstat()
    if getattr(info, 'st_file_attributes', 0) & _RECALL_ATTRIBUTES:
        raise ValueError('Make the shared project available locally before copying it for offline use.')


@dataclass(frozen=True)
class OfflineWorkspace:
    folder: SharedProjectFolder
    shared: Path | None = None

    @classmethod
    def from_path(cls, path, shared_path=''):
        if not path:
            raise ValueError('Choose an offline project folder.')
        local = Path(path)
        # Compare lexically before any filesystem call, even when the shared
        # volume or original folder is not available.
        shared = Path(os.path.normpath(shared_path)) if shared_path else None
        if (not local.is_absolute() or '..' in local.parts or os.fspath(local).startswith(('//', chr(92) * 2))
                or (shared is not None and (local.is_relative_to(shared) or shared.is_relative_to(local)))):
            raise ValueError('Choose a local folder separate from the shared workspace.')
        try:
            for parent in (*reversed(local.parents), local):
                _directory_stamp(parent)
        except (OSError, ValueError) as exc:
            raise ValueError('The offline project folder is no longer available.') from exc
        return cls(SharedProjectFolder.from_path(local), shared)

    def save_target(self, destination, *, existing_bundle=False):
        target = Path(destination)
        if target.parent != self.path:
            if existing_bundle:
                return self.project_path(target)
            raise ValueError('Choose a project directly in the offline folder.')
        _safe_basename(target.name)
        if target.name.startswith('.') or not self.folder.unchanged():
            raise ValueError('Choose a project directly in the offline folder.')
        try:
            self._resident_project(target)
        except FileNotFoundError:
            pass  # The atomic local-save workflow checks the new name again.
        return target

    @property
    def path(self):
        return self.folder.path

    def _archive_stamp(self, source):
        source = Path(source)
        if (not source.is_absolute() or source.suffix.casefold() != PACKAGE_SUFFIX
                or '..' in source.parts or source.drive.startswith(('//', chr(92) * 2))
                or os.fspath(source).startswith('//')
                or (self.shared is not None and source.is_relative_to(self.shared))):
            raise ValueError(_LOCAL_ARCHIVE)
        try:
            # Reject aliases before validating or opening an archive reached through them.
            for parent in reversed(source.parents):
                _directory_stamp(parent)
            return self._resident_project(source)
        except (ValueError, OSError) as exc:
            raise ValueError(_LOCAL_ARCHIVE) from exc

    def review_package(self, source):
        if not self.folder.unchanged():
            raise ValueError(_IMPORT_CHANGED)
        path = Path(source)
        stamp = self._archive_stamp(path)
        review = review_import(path)
        if review.stamp != stamp or self._archive_stamp(path) != stamp or not self.folder.unchanged():
            raise ValueError(_IMPORT_CHANGED)
        return review

    def import_package(self, review, current=lambda: True):
        if not isinstance(review, ImportReview):
            raise ValueError(_IMPORT_CHANGED)

        def unchanged():
            try:
                return (current() and self.folder.unchanged()
                        and self._archive_stamp(review.package) == review.stamp)
            except (OSError, ValueError):
                return False

        if not unchanged():
            raise ValueError(_IMPORT_CHANGED)
        return unpack_package(review, self.path, unchanged)

    def _bundle_project(self, package):
        if package.parent != self.path or _BUNDLE.fullmatch(package.name) is None:
            raise ValueError(_BAD_BUNDLE)
        stamp = _directory_stamp(package)
        project = None
        for i, member in enumerate(package.iterdir()):
            if i >= 2:
                raise ValueError(_BAD_BUNDLE)
            if member.name == 'Sources':
                _directory_stamp(member)
                continue
            if project is not None or member.name.startswith('.'):
                raise ValueError(_BAD_BUNDLE)
            _safe_basename(member.name)
            self._resident_project(member)
            project = member
        if project is None or _directory_stamp(package) != stamp:
            raise ValueError(_BAD_BUNDLE)
        return project, stamp

    def projects(self):
        if not self.folder.unchanged():
            raise ValueError('The offline project folder is no longer available.')
        result = []
        for i, candidate in enumerate(self.path.iterdir()):
            if i >= MAX_LIST:
                raise ValueError('The selected folder exceeds the 5,000-entry project list limit.')
            try:
                if _BUNDLE.fullmatch(candidate.name):
                    candidate, _ = self._bundle_project(candidate)
                elif candidate.suffix.lower() == '.fcad' and not candidate.name.startswith('.'):
                    _safe_basename(candidate.name)
                    self._resident_project(candidate)
                else:
                    continue
            except (OSError, ValueError):
                continue
            result.append(candidate)
        if not self.folder.unchanged():
            raise ValueError('The offline project folder is no longer available.')
        return tuple(sorted(result, key=lambda project: (project.name.casefold(), str(project))))

    @staticmethod
    def package_candidate(root, source):
        """Recognize the reserved package path without reading outside the local root."""
        return (isinstance(root, (str, Path)) and bool(root) and source.parent.parent == Path(root)
                and _BUNDLE.fullmatch(source.parent.name) is not None)

    def project_path(self, source):
        source = Path(source)
        _safe_basename(source.name)
        bundled = source.parent != self.path
        if (source.name.startswith('.') or (bundled and (
                source.parent.parent != self.path or _BUNDLE.fullmatch(source.parent.name) is None))
                or not self.folder.unchanged()):
            raise ValueError('Choose a project directly in the offline folder.')
        if bundled:
            project, _ = self._bundle_project(source.parent)
            if project.name != source.name:
                raise ValueError(_BAD_BUNDLE)
            return project
        self._resident_project(source)
        return source

    @staticmethod
    def _resident_project(source):
        st = source.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or getattr(
                st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
            raise ValueError('Select a regular local file, not a linked path.')
        _resident_source(source, st)
        return _identity(st)

    def _verify_package_sources(self, package, pins, total):
        container = package / 'Sources'
        expected = defaultdict(set)
        for pin in pins:
            expected[pin.digest].add(pin.name)
        if not expected:
            if os.path.lexists(container):
                raise ValueError(_BAD_REVISION)
            return {}, {}
        try:
            directories = {container: _directory_stamp(container)}
            # Compare names as strings, not Paths: Windows Paths ignore case.
            actual = set()
            for revision in container.iterdir():
                if revision.name not in expected or revision.name in actual:
                    raise ValueError(_BAD_REVISION)
                actual.add(revision.name)
                directories[revision] = _directory_stamp(revision)
                members = set()
                for member in revision.iterdir():
                    if member.name not in expected[revision.name] or member.name in members:
                        raise ValueError(_BAD_REVISION)
                    members.add(member.name)
                if members != expected[revision.name]:
                    raise ValueError(_BAD_REVISION)
            if actual != expected.keys():
                raise ValueError(_BAD_REVISION)
            files = {}
            for pin in pins:
                revision = container / pin.digest
                if any(_directory_stamp(path) != directories[path] for path in (container, revision)):
                    raise ValueError(_BUNDLE_CHANGED)
                local = revision / pin.name
                observed = self._resident_project(local)
                data, stamp = _read_local(local, min(MAX_PIN_BYTES, MAX_PACKAGE_BYTES - total), observed)
                total += len(data)
                if sha256(data).hexdigest() != pin.digest or _references(data):
                    raise ValueError(_BAD_REVISION)
                load_snapshot(BytesIO(data))
                files[local] = stamp
            return directories, files
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(_BAD_REVISION) from exc

    def _checked_project(self, source, *, require_bundle=False, recovery_draft=False):
        # The recovery vault helper is the only caller that permits drafts.
        # Their exact source inventory is checked with the same bundle rules.
        project = self.project_path(source)
        bundle = project.parent if project.parent != self.path else None
        if (require_bundle or recovery_draft) and bundle is None:
            raise ValueError(_BAD_BUNDLE)
        directories = {bundle: _directory_stamp(bundle)} if bundle else {}
        data, stamp = _read_local(project, MAX_PROJECT_BYTES, self._resident_project(project))
        if recovery_draft:
            pins = _recovery_references(data)
        else:
            pins = _references(data)
        if pins and bundle is None:
            raise LinkedOfflineCopyRequired('This project has linked source files. Use a portable project package for offline work.')
        files = {}
        if bundle:
            observed_dirs, files = self._verify_package_sources(bundle, pins, len(data))
            directories.update(observed_dirs)
        selected = tuple((pin, path, files[path]) for pin in pins
                         for path in (bundle / 'Sources' / pin.digest / pin.name,))
        return data, OfflineExport(self, ExportReview(project, stamp, pins), tuple(directories.items()), selected)

    def _unchanged_export(self, review):
        try:
            self.project_path(review.revision.project)
            return (all(_directory_stamp(path) == observed for path, observed in review.directories)
                    and self._resident_project(review.revision.project) == review.revision.stamp
                    and all(self._resident_project(path) == observed for _, path, observed in review.sources))
        except (OSError, ValueError):
            return False

    def open_project(self, source):
        data, review = self._checked_project(source)
        snapshot = _load(data)
        if not self._unchanged_export(review):
            raise ValueError(_BUNDLE_CHANGED)
        return snapshot, review.revision.stamp

    def review_package_export(self, source, *, require_bundle=True):
        _, review = self._checked_project(source, require_bundle=require_bundle)
        if not self._unchanged_export(review):
            raise ValueError(_EXPORT_CHANGED)
        return review

    def _require_resident_save_review(self, review, current):
        if (not isinstance(review, OfflineExport) or review.workspace != self
                or review.revision.project.parent.parent != self.path
                or not current() or not self._unchanged_export(review)):
            raise ValueError('The offline project or its sources changed. Reopen it before saving.')

    def save_reviewed_bundle(self, review, write_snapshot, current):
        """Replace only the native model; the reviewed pin inventory must stay exact."""
        self._require_resident_save_review(review, current)
        target = review.revision.project
        # A staging file must not masquerade as a second project inside the
        # bundle. A temporary sibling still permits an atomic replacement.
        with TemporaryDirectory(prefix='.linked-offline-save-', dir=self.path) as staging:
            pending = Path(staging)/target.name
            write_snapshot(pending)
            observed = self._resident_project(pending)
            data, _ = _read_local(pending, MAX_PROJECT_BYTES, observed)
            required = _references(data)
            if set(required) - set(review.revision.pins):
                raise ValueError('The edited project needs a source revision that is not in this offline package.')
            if required != review.revision.pins:
                raise ValueError('The set of linked versions changed. Use Save As to create a new offline package.')
            if len(data) + sum(stamp[2] for _, _, stamp in review.sources) > MAX_PACKAGE_BYTES:
                raise ValueError('The project and its sources exceed the offline package limit.')
            # Parsing also verifies graph/history, not merely the pin names.
            _load(data)
            self._require_resident_save_review(review, current)
            if self._resident_project(pending) != observed:
                raise ValueError('The offline project or its sources changed. Reopen it before saving.')
            os.replace(pending, target)
        return target

    def read_pinned_source(self, project, pin, expected, *, maximum):
        """Read an immutable source from the current resident bundle, not from its original location."""
        if not isinstance(pin, Pin) or expected is None:
            raise ValueError(_BAD_REVISION)
        path = self.project_path(project)
        if path.parent == self.path:
            raise ValueError('Open the saved offline package before inspecting its pinned source.')
        if self._resident_project(path) != expected:
            raise ValueError('The offline project changed on disk. Reopen it before inspecting its pinned source.')
        reviewed = self.review_package_export(path)
        if reviewed.revision.stamp != expected:
            raise ValueError(_BUNDLE_CHANGED)
        return self._read_reviewed_pin(reviewed, pin, maximum=maximum)

    def _read_reviewed_pin(self, reviewed, pin, *, maximum):
        if reviewed.workspace != self or not isinstance(pin, Pin):
            raise ValueError(_BAD_REVISION)
        match = next(((source, stamp) for candidate, source, stamp in reviewed.sources if candidate == pin), None)
        if match is None:
            raise ValueError('The active source revision is not pinned in this saved offline package.')
        source, stamp = match
        if not self._unchanged_export(reviewed):
            raise ValueError(_BUNDLE_CHANGED)
        data, _ = _read_local(source, min(maximum, MAX_PIN_BYTES), stamp)
        payload = OfflinePinnedSource(reviewed, pin, data)
        if not self.pinned_source_current(payload):
            raise ValueError(_BAD_REVISION)
        return payload

    def pinned_source_current(self, payload):
        return (isinstance(payload, OfflinePinnedSource) and payload.review.workspace == self
                and payload.pin in payload.review.revision.pins
                and sha256(payload.data).hexdigest() == payload.pin.digest
                and self._unchanged_export(payload.review))

    def package_export_target(self, destination):
        destination = Path(destination)
        if (destination.parent != self.path or destination.suffix.casefold() != PACKAGE_SUFFIX
                or destination.name.startswith('.') or not self.folder.unchanged()):
            raise ValueError(_OFFLINE_DESTINATION)
        _safe_basename(destination.with_suffix('.fcad').name)
        wanted = destination.name.casefold()
        for i, member in enumerate(self.path.iterdir()):
            if i >= MAX_LIST:
                raise ValueError('The selected folder exceeds the 5,000-entry project list limit.')
            if member.name.casefold() == wanted:
                raise FileExistsError(_PACKAGE_EXISTS)
        return destination

    def export_reviewed_package(self, review, destination, current=lambda: True):
        if not isinstance(review, OfflineExport) or review.workspace != self:
            raise ValueError(_EXPORT_CHANGED)
        target = self.package_export_target(destination)

        def unchanged():
            if not current() or not self._unchanged_export(review):
                return False
            self.package_export_target(target)
            return True

        if not unchanged():
            raise ValueError(_EXPORT_CHANGED)
        selections = {pin: (path, stamp) for pin, path, stamp in review.sources}
        return export_package(review.revision, selections, target, unchanged)


def _require_distinct_folders(origin, destination):
    if (origin.stamp == destination.stamp or origin.path.is_relative_to(destination.path)
            or destination.path.is_relative_to(origin.path)):
        raise ValueError('Choose a local folder separate from the shared workspace.')


class LinkedOfflineCopyRequired(ValueError):
    """The selected project needs its reviewed linked revisions."""


def review_offline_project(source, origin, destination):
    if not isinstance(origin, SharedProjectFolder) or not isinstance(destination, SharedProjectFolder):
        raise ValueError('Choose both a shared project folder and a separate local folder.')
    source = Path(source)
    _safe_basename(source.name)
    if source.parent != origin.path or source.name.startswith('.'):
        raise ValueError('Choose a visible project directly in the shared folder.')
    _require_distinct_folders(origin, destination)
    if not origin.unchanged() or not destination.unchanged():
        raise ValueError(_OFFLINE_REVIEW_STALE)
    _resident_source(source)
    data, stamp = _read_local(source, MAX_PROJECT_BYTES)
    if _references(data):
        raise LinkedOfflineCopyRequired('This project has linked source files. Use a portable project package for offline work.')
    _load(data)
    if not origin.unchanged() or not destination.unchanged():
        raise ValueError(_OFFLINE_REVIEW_STALE)
    return OfflineProjectReview(origin, SharedImport(source, stamp, sha256(data).hexdigest(), destination))


def write_offline_project(review, name, current=lambda: True):
    origin, revision = review.origin, review.revision
    _require_distinct_folders(origin, revision.destination)

    def reviewed_workspace():
        if not current() or not origin.unchanged() or not revision.destination.unchanged():
            return False
        _resident_source(revision.source)
        return True

    if not reviewed_workspace():
        raise ValueError(_OFFLINE_REVIEW_STALE)
    return publish_shared_copy(revision, name, reviewed_workspace)
