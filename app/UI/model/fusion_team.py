"""Autodesk Platform Services Data Management for Fusion Team user files."""
from dataclasses import dataclass, field
from hashlib import sha1
from io import BytesIO
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests
from PIL import Image

from UI.model.portable_project import MAX_PROJECT_BYTES


_API = 'https://developer.api.autodesk.com'
_JSON_API = 'application/vnd.api+json'
_STORAGE = 'urn:adsk.objects:os.object:'
_DESIGN = 'versions:autodesk.fusion360:Design'
_FILE = 'versions:autodesk.core:File'
_THUMBNAIL_ID = r'[A-Za-z0-9_-]{1,2048}'
_THUMBNAIL_PATH = '/modelderivative/v2/designdata/'
_MAX_THUMBNAIL_BYTES = 1024 * 1024
_INVALID = 'Unexpected Autodesk response. Refresh the folder before trying again.'
_CHANGED = 'The cloud version changed. Refresh the folder and review both copies.'


class FusionError(Exception):
    """Only public, credential-free diagnostics may cross into the UI."""


class Conflict(FusionError):
    pass


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    kind: str
    web: str = ''
    # Optional tip metadata does not change the identity of a browser entry.
    number: int = field(default=0, compare=False)
    modified: str = field(default='', compare=False)
    thumbnail: str = field(default='', compare=False)


@dataclass(frozen=True)
class Revision:
    """A read-only history row, distinct from a writable file's current Version."""
    number: int
    modified: str
    id: str
    item: str
    name: str
    author: str
    thumbnail: str
    kind: str


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    root: str
    web: str
    hub: str = ''
    scopes: tuple[str, ...] = ()
    extension: str = ''
    project_type: str = ''


@dataclass(frozen=True)
class Version:
    item: str
    id: str
    number: int
    name: str
    storage: str
    modified: str = ''


def _check(condition):
    if not condition:
        raise FusionError(_INVALID)


def _check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise FusionError('Opening cancelled.')


def _string(s):
    _check(isinstance(s, str) and s and s.isprintable() and s not in ('.', '..'))
    return s


def _label(value):
    return value if isinstance(value, str) and value.isprintable() and len(value) <= 256 else ''


def _key(value):
    return quote(_string(value), safe='')


def _object(obj):
    _check(isinstance(obj, dict))
    return obj


def _ref(obj, name, kind):
    relation = _object(_object(_object(obj.get('relationships')).get(name)).get('data'))
    _check(relation.get('type') == kind)
    return _string(relation.get('id'))


def _included_tip(row, tips):
    """Optional metadata belongs only to the exact tip of this item."""
    relation = _object(row.get('relationships', {})).get('tip')
    if not isinstance(relation, dict) or not relation.get('data'):
        return {}
    tip = tips.get(_ref(row, 'tip', 'versions'), {})
    parent = _object(tip.get('relationships', {})).get('item')
    if isinstance(parent, dict) and parent.get('data') and _ref(tip, 'item', 'items') != row.get('id'):
        return {}
    return tip


def _thumbnail_id(version):
    """Keep only an opaque Model Derivative ID, never APS links or their query strings."""
    relations = _object(version.get('relationships', {}))
    for kind in ('thumbnails', 'derivatives'):
        relation = relations.get(kind)
        if not isinstance(relation, dict):
            continue
        data = relation.get('data')
        if isinstance(data, dict) and data.get('type') == kind:
            identity = data.get('id')
            if isinstance(identity, str) and re.fullmatch(_THUMBNAIL_ID, identity):
                return identity
        if kind == 'thumbnails':
            meta = relation.get('meta')
            link = meta.get('link') if isinstance(meta, dict) else None
            href = link.get('href') if isinstance(link, dict) else None
            if isinstance(href, str):
                path = href.partition('?')[0].removeprefix(_API)
                match = re.fullmatch(f'{_THUMBNAIL_PATH}({_THUMBNAIL_ID})/thumbnail', path)
                if match:
                    return match[1]
    return ''


def _modified(attrs):
    return _label(attrs.get('lastModifiedTime')) or _label(attrs.get('createTime'))


def _revision(row, item):
    _check(_object(row).get('type') == 'versions' and _ref(row, 'item', 'items') == item)
    attrs = _object(row.get('attributes'))
    number = attrs.get('versionNumber')
    extension = _object(attrs.get('extension')).get('type')
    _check(type(number) is int and number > 0 and extension in (_DESIGN, _FILE))
    return Revision(number, _modified(attrs), _string(row.get('id')), item,
                    _string(attrs.get('name') or attrs.get('displayName')),
                    _label(attrs.get('createUserName')) or _label(attrs.get('lastModifiedUserName')),
                    _thumbnail_id(row), 'designs' if extension == _DESIGN else 'items')


def _archive_record(payload):
    """Fusion Team can return a collection even for a single requested format."""
    data = payload.get('data')
    if isinstance(data, list):
        if len(data) != 1:
            raise FusionError('Autodesk did not return a unique archive for this version.')
        data = data[0]
    if (not isinstance(data, dict) or data.get('type') not in ('jobs', 'downloads')
            or not isinstance(data.get('id'), str) or not data['id']):
        raise FusionError('Autodesk returned an invalid archive or job record.')
    return data


def _trusted(url, *, web=False):
    try:
        parts = urlsplit(_string(url))
        host = parts.hostname or ''
        if (parts.scheme != 'https' or parts.port not in (443, None) or parts.username is not None
                or '\\' in parts.netloc or not parts.netloc.isascii()):
            return False
    except (ValueError, FusionError):
        return False
    if web:
        return (host.endswith(('.autodesk.com', '.autodesk360.com'))
                and re.fullmatch(r'[a-z0-9.-]+(?::443)?', parts.netloc.lower()) is not None
                and all(part and not part.startswith('-') and not part.endswith('-')
                        for part in host.split('.'))
                and '\\' not in url and ' ' not in url)
    return (host.endswith('.amazonaws.com') or host == 'developer.api.autodesk.com'
            or re.fullmatch(r'cdn\.[a-z0-9-]+\.oss\.api\.autodesk\.com', host) is not None)


def web_view_url(url):
    """Only APS resource links may be opened by the system browser."""
    return url if _trusted(url, web=True) else ''


def _web_view(resource):
    links = resource.get('links')
    link = links.get('webView') if isinstance(links, dict) else None
    return web_view_url(link.get('href')) if isinstance(link, dict) else ''


def _oss(storage):
    _check(_string(storage).startswith(_STORAGE))
    bucket, slash, key = storage[len(_STORAGE):].partition('/')
    _check(slash)
    return f'/oss/v2/buckets/{_key(bucket)}/objects/{_key(key)}'


def _archive_storage(record):
    # Fusion's downloads endpoint returns an escaped key in the OSS URN
    # (e.g. Gear%20GT2.f3d). _oss will encode it as a path segment once.
    storage = _ref(record, 'storage', 'objects')
    prefix, slash, key = storage.partition('/')
    _check(prefix.startswith(_STORAGE) and slash)
    try:
        decoded = unquote(key, errors='strict')
    except UnicodeDecodeError:
        raise FusionError('Autodesk returned an invalid archive storage key.') from None
    if not decoded.isprintable() or any(s in ('', '.', '..') for s in decoded.split('/')):
        raise FusionError('Autodesk returned an invalid archive storage key.')
    return prefix + '/' + decoded


def _data(project):
    return '/data/v1/projects/' + _key(project)


def _resource(kind, identity):
    return {'data': {'type': kind, 'id': identity}}


def _read_response(response, limit):
    body = bytearray()
    for chunk in response.iter_content(64 * 1024):
        if len(body) + len(chunk) > limit:
            raise FusionError('The cloud response exceeds the size limit.')
        body.extend(chunk)
    return bytes(body)


class FusionTeam:
    """One user session. Token and signed links never go into project metadata."""

    def __init__(self, token, *, request=None):
        # A session supplies a fresh token before each APS request, including
        # those inside multi-step transfers. Fixed tokens remain supported.
        self._token = token if callable(token) else _string(token)
        self._request = request or requests.request

    def _send(self, method, url, *, signed=False, job_result=None, renew=False,
              limit=16 * 1024 * 1024, timeout=(10, 90), **kwargs):
        headers = kwargs.pop('headers', {})
        if signed:
            _check(_trusted(url))
        else:
            _check(url.startswith(_API + '/'))
            token = self._token(renew=renew) if callable(self._token) else self._token
            headers['Authorization'] = 'Bearer ' + _string(token)
        try:
            with self._request(method, url, headers=headers, allow_redirects=False,
                               timeout=timeout, stream=True, **kwargs) as response:
                if response.status_code in (409, 412):
                    raise Conflict(_CHANGED)
                if (response.status_code == 401 and not signed and method == 'GET'
                        and not renew and callable(self._token)):
                    # A token can expire in flight. Never replay a mutation or a signed URL.
                    return self._send(method, url, job_result=job_result, renew=True,
                                      limit=limit, timeout=timeout, **kwargs)
                if response.status_code in (401, 403):
                    raise FusionError('Sign in again or check your Fusion Team permissions.')
                if response.status_code == 429:
                    raise FusionError('Autodesk is busy. Wait before trying again.')
                if response.status_code == 303 and job_result:
                    # APS redirects a completed conversion to a download resource.
                    # Never forward the bearer token through an arbitrary redirect.
                    target = urljoin(url, response.headers.get('Location', ''))
                    _check(target.startswith(_API + job_result)
                           and '/' not in target[len(_API + job_result):]
                           and not urlsplit(target).fragment and not urlsplit(target).query)
                    return self._send('GET', target)
                if response.status_code not in (200, 201, 204) and not (
                        response.status_code == 202 and not signed and url.endswith('/downloads')):
                    raise FusionError('Autodesk could not complete the request. Refresh before retrying.')
                return _read_response(response, MAX_PROJECT_BYTES if signed else limit)
        except requests.RequestException:
            raise FusionError('Connection interrupted. Refresh to check the cloud version before retrying.') from None

    def _api(self, path, body=None, *, job_result=None):
        kwargs = {}
        if body is not None:
            media = _JSON_API if path.startswith('/data/') else 'application/json'
            kwargs = {'headers': {'Content-Type': media, 'Accept': media}, 'json': body}
        raw = self._send('GET' if body is None else 'POST', _API + path, job_result=job_result, **kwargs)
        try:
            return _object(json.loads(raw))
        except (ValueError, RecursionError):
            raise FusionError(_INVALID) from None

    def _pages(self, path):
        seen = set()
        page = path
        while page:
            _check(page not in seen and len(seen) < 1000)
            seen.add(page)
            payload = self._api(page)
            rows = payload.get('data')
            _check(isinstance(rows, list))
            included = payload.get('included', [])
            _check(isinstance(included, list))
            yield rows, included
            more = _object(payload.get('links', {})).get('next')
            if not more:
                break
            href = more.get('href') if isinstance(more, dict) else more
            try:
                target = urlsplit(urljoin(_API + page, _string(href)))
            except ValueError:
                raise FusionError(_INVALID) from None
            _check(target.scheme == 'https' and target.netloc == 'developer.api.autodesk.com'
                   and unquote(target.path) == unquote(path) and target.query and not target.fragment)
            page = path + '?' + target.query

    def _list(self, path, kinds):
        result = []
        for rows, included in self._pages(path):
            tips = {_string(row.get('id')): row for row in included if _object(row).get('type') == 'versions'}
            for row in rows:
                kind = _object(row).get('type')
                if kind not in kinds:
                    continue
                attrs = _object(row.get('attributes'))
                extension = _object(attrs.get('extension', {})).get('type', '')
                if kind == 'hubs' and extension not in ('hubs:autodesk.core:Hub', 'hubs:autodesk.a360:PersonalHub'):
                    continue
                tip = _included_tip(row, tips) if kind == 'items' and tips else {}
                version = _object(tip.get('attributes', {}))
                if kind == 'items':
                    if (extension == 'items:autodesk.fusion360:Design'
                            or _object(version.get('extension', {})).get('type') == _DESIGN):
                        kind = 'designs'
                    elif extension != 'items:autodesk.core:File':
                        continue
                name = attrs.get('displayName') or attrs.get('name')
                number = version.get('versionNumber')
                result.append(Entry(_string(row.get('id')), _string(name), kind, _web_view(row),
                                    number if type(number) is int and number > 0 else 0,
                                    _modified(version), _thumbnail_id(tip)))
        return tuple(sorted(result, key=lambda x: (x.kind, x.name.casefold(), x.id)))

    def hubs(self):
        return self._list('/project/v1/hubs', ('hubs',))

    def projects(self, hub):
        return self._list('/project/v1/hubs/' + _key(hub) + '/projects', ('projects',))

    def project(self, hub, project):
        data = _object(self._api(f'/project/v1/hubs/{_key(hub)}/projects/{_key(project)}').get('data'))
        _check(data.get('id') == project and data.get('type') == 'projects')
        if 'data' in _object(_object(data.get('relationships')).get('hub', {})):
            _check(_ref(data, 'hub', 'hubs') == hub)
        attrs = _object(data.get('attributes'))
        scopes = attrs.get('scopes', [])
        _check(isinstance(scopes, list))
        extension = _object(attrs.get('extension', {}))
        details = _object(extension.get('data') or {})
        return Project(project, _string(attrs.get('name')), _ref(data, 'rootFolder', 'folders'),
                       _web_view(data), hub, tuple(_string(scope) for scope in scopes),
                       _label(extension.get('type')), _label(details.get('projectType')))

    def contents(self, project, folder):
        return self._list(f'{_data(project)}/folders/{_key(folder)}/contents', ('folders', 'items'))

    def versions(self, project: str, item: str) -> tuple[Revision, ...]:
        """List the item's versions newest first, without fetching their contents."""
        revisions = {}
        for rows, _ in self._pages(f'{_data(project)}/items/{_key(item)}/versions'):
            for row in rows:
                revision = _revision(row, item)
                previous = revisions.setdefault(revision.id, revision)
                _check(previous.number == revision.number and previous.kind == revision.kind)
        return tuple(sorted(revisions.values(), key=lambda rev: rev.number, reverse=True))

    def thumbnail(self, thumbnail: str) -> bytes:
        """Fetch one APS preview by ID. Never follow links or request model translation."""
        _check(re.fullmatch(_THUMBNAIL_ID, _string(thumbnail)))
        url = f'{_API}{_THUMBNAIL_PATH}{thumbnail}/thumbnail?width=200&height=200'
        data = self._send('GET', url, limit=_MAX_THUMBNAIL_BYTES, timeout=(4, 8))
        try:
            with Image.open(BytesIO(data), formats=('PNG', 'JPEG')) as image:
                _check(max(image.size) <= 400 and getattr(image, 'n_frames', 1) == 1)
                image.load()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise FusionError('Invalid Autodesk thumbnail.') from None
        return data

    def revision_data(self, project: str, revision: Revision, cancel) -> tuple[str, bytes]:
        """Read a pinned historical revision. Neither branch resolves the current tip."""
        _check_cancelled(cancel)
        if revision.kind == 'designs':
            formats = self._download_formats(project, revision.id)
            _check_cancelled(cancel)
            if not formats:
                raise FusionError('This design has no available Fusion archive format.')
            fmt = 'f3z' if 'f3z' in formats else 'f3d'
            actual, data = self.archive(project, revision.id, fmt, cancel, with_format=True)
            suffix = '.' + actual
        else:
            _check(revision.kind == 'items')
            path = f'{_data(project)}/versions/{_key(revision.id)}'
            row = _object(self._api(path).get('data'))
            selected = _revision(row, revision.item)
            _check(selected.id == revision.id and selected.number == revision.number
                   and selected.kind == revision.kind and selected.name == revision.name)
            suffix = Path(selected.name).suffix.lower()
            _check(re.fullmatch(r'\.[a-z0-9_-]+', suffix))
            _check_cancelled(cancel)
            data = self._read_object(_ref(row, 'storage', 'objects'), cancel)
        _check_cancelled(cancel)
        return suffix, data

    def tip(self, project, item):
        data = _object(self._api(f'{_data(project)}/items/{_key(item)}/tip').get('data'))
        _check(data.get('type') == 'versions' and _ref(data, 'item', 'items') == item)
        attrs = _object(data.get('attributes'))
        number = attrs.get('versionNumber')
        _check(type(number) is int and number > 0
               and _object(attrs.get('extension')).get('type') == _FILE)
        return Version(item, _string(data.get('id')), number, _string(attrs.get('name')),
                       _ref(data, 'storage', 'objects'), _label(attrs.get('lastModifiedTime')))

    def download(self, version):
        return self._read_object(version.storage)

    def _read_object(self, storage, cancel=None):
        ticket = self._api(_oss(storage) + '/signeds3download')
        _check_cancelled(cancel)
        if ticket.get('status') != 'complete':
            raise FusionError('The file is still being prepared. Try again shortly.')
        size = ticket.get('size')
        _check(type(size) is int and 0 < size <= MAX_PROJECT_BYTES)
        data = self._send('GET', ticket.get('url'), signed=True)
        _check(len(data) == size)
        if ticket.get('sha1'):
            _check(sha1(data, usedforsecurity=False).hexdigest() == _string(ticket['sha1']).lower())
        return data

    def archive_formats(self, project, item):
        base = _data(project)
        tip = _object(self._api(f'{base}/items/{_key(item)}/tip').get('data'))
        _check(tip.get('type') == 'versions' and _ref(tip, 'item', 'items') == item)
        _check(_object(_object(tip.get('attributes')).get('extension')).get('type') == _DESIGN)
        version = _string(tip.get('id'))
        return version, self._download_formats(project, version)

    def _download_formats(self, project, version):
        base = _data(project)
        info = _object(self._api(f'{base}/versions/{_key(version)}/downloadFormats').get('data'))
        _check(info.get('type') == 'downloadFormats')
        formats = _object(info.get('attributes')).get('formats')
        _check(isinstance(formats, list))
        return tuple(fmt for fmt in ('f3d', 'f3z') if any(
            _object(row).get('fileType') == fmt for row in formats))

    def archive(self, project, version, fmt, cancel, *, with_format=False):
        """Ask Autodesk for the exact revision. An F3Z request may yield a single F3D."""
        _check(fmt in ('f3d', 'f3z'))
        base = _data(project)
        body = {'jsonapi': {'version': '1.0'}, 'data': {
            'type': 'downloads', 'attributes': {'format': {'fileType': fmt}},
            'relationships': {'source': _resource('versions', _string(version))}}}
        record = _archive_record(self._api(base + '/downloads', body))
        job = _key(record.get('id'))
        from_job = record['type'] == 'jobs'
        deadline = monotonic() + 600
        while record.get('type') == 'jobs':
            status = _object(record.get('attributes')).get('status')
            if status == 'failed' or monotonic() > deadline:
                raise FusionError('Autodesk could not prepare the archive in time.')
            _check(status in ('queued', 'processing', 'finished') and _key(record.get('id')) == job)
            if cancel.wait(2):
                raise FusionError('Archive download cancelled.')
            record = _archive_record(self._api(base + '/jobs/' + job, job_result=base + '/downloads/'))
        # The result of a version-scoped POST or its own job normally carries
        # only a storage relationship. If APS echoes the source, verify it too.
        relations = _object(record.get('relationships'))
        if 'source' in relations and _ref(record, 'source', 'versions') != version:
            raise FusionError('Autodesk returned an archive for another version.')
        if 'source' not in relations and from_job and _key(record['id']) != job:
            raise FusionError('Autodesk returned an archive from another job.')
        actual = _object(_object(record.get('attributes')).get('format')).get('fileType')
        if actual != fmt and (fmt, actual) != ('f3z', 'f3d'):
            raise FusionError('Autodesk returned an unexpected archive format.')
        if cancel.is_set():
            raise FusionError('Archive download cancelled.')
        storage = _archive_storage(record)
        # Prepared archives can live outside the source project's OSS bucket.
        # Use the temporary download link when present, without an APS token.
        meta = relations['storage'].get('meta')
        link = meta.get('link') if isinstance(meta, dict) else None
        href = link.get('href') if isinstance(link, dict) else None
        if href and _trusted(href) and urlsplit(href).query:
            data = self._send('GET', href, signed=True)
        else:
            data = self._read_object(storage, cancel)
        if with_format:
            from UI.model.f3z_import import container_format
            try:
                actual = container_format(data, actual)
            except ValueError:
                raise FusionError('Invalid or oversized Fusion archive.') from None
            return actual, data
        return data

    def _upload(self, project, folder, name, data, previous):
        body = {'jsonapi': {'version': '1.0'}, 'data': {
            'type': 'objects', 'attributes': {'name': name},
            'relationships': {'target': _resource('folders', folder)}}}
        target = _object(self._api(_data(project) + '/storage', body).get('data'))
        _check(target.get('type') == 'objects')
        storage = _string(target.get('id'))
        if previous is not None and storage == previous.storage:
            raise Conflict(_CHANGED)
        path = _oss(storage) + '/signeds3upload'
        ticket = self._api(path + '?parts=1')
        urls = ticket.get('urls')
        _check(isinstance(urls, list) and len(urls) == 1)
        key = _string(ticket.get('uploadKey'))
        self._send('PUT', urls[0], data=data, signed=True)
        completed = self._api(path, {'uploadKey': key})
        _check(completed.get('objectId') == storage and type(completed.get('size')) is int
               and completed['size'] == len(data))
        if completed.get('sha1'):
            _check(sha1(data, usedforsecurity=False).hexdigest() == _string(completed['sha1']).lower())
        return storage

    def publish(self, project, folder, name, data, previous=None, *, before_commit=None):
        """Create a file or append one version. A write is never silently replayed."""
        _check(_string(name) not in ('.', '..') and not any(c in name for c in '/\\:')
               and isinstance(data, bytes) and 0 < len(data) <= MAX_PROJECT_BYTES)
        if previous is not None and (previous.name != name or self.tip(project, previous.item) != previous):
            raise Conflict(_CHANGED)
        storage = self._upload(project, folder, name, data, previous)
        if previous is not None and self.tip(project, previous.item) != previous:
            raise Conflict(_CHANGED)
        # Uploading an object can take minutes. Recheck the approved local
        # revision before creating an item/version that references it.
        if before_commit is not None:
            before_commit()
        version = {'type': 'versions', 'attributes': {'name': name, 'extension': {
            'type': _FILE, 'version': '1.0'}},
            'relationships': {'storage': _resource('objects', storage)}}
        body = {'jsonapi': {'version': '1.0'}}
        if previous is None:
            version['id'] = '1'
            body['included'] = [version]
            body['data'] = {'type': 'items', 'attributes': {'displayName': name, 'extension': {
                'type': 'items:autodesk.core:File', 'version': '1.0'}}, 'relationships': {
                    'tip': _resource('versions', '1'), 'parent': _resource('folders', folder)}}
            created = _object(self._api(_data(project) + '/items', body).get('data'))
            _check(created.get('type') == 'items')
            item = _string(created.get('id'))
            expected_id = _ref(created, 'tip', 'versions')
        else:
            item = previous.item
            version['relationships']['item'] = _resource('items', item)
            body['data'] = version
            created = _object(self._api(_data(project) + '/versions', body).get('data'))
            _check(created.get('type') == 'versions')
            expected_id = _string(created.get('id'))
        tip = self.tip(project, item)
        if (tip.id != expected_id or tip.storage != storage or tip.name != name
                or tip.number != (previous.number + 1 if previous else 1)):
            raise Conflict('A concurrent change was detected. Review version history in Fusion Team.')
        return tip
