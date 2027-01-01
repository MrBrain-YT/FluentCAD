"""Fusion Team history and preview requests, with in-memory APS responses only."""
from base64 import urlsafe_b64encode
from io import BytesIO
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import quote

from PIL import Image

from UI.model.fusion_team import Entry, FusionError, FusionTeam, Revision
from test_fusion_archive_wire import API, ARCHIVE, BASE, LEAF
from test_fusion_team import DATA, F, ITEM, P, SIGNED, response, tip


VERSIONS = f'{BASE}/items/{quote(ITEM, safe="")}/versions'
PREVIEWS = '/modelderivative/v2/designdata/'
MODIFIED = '2026-12-10T12:15:20.000Z'
CREATED = '2026-12-10T11:15:20.000Z'


def version(number, *, design=False, item=ITEM):
    row = tip(number)['data']
    row['id'] = f'urn:adsk.wipprod:fs.file:vf.{item.split(":")[-1]}?version={number}'
    row['attributes'].update(name='Part.STEP', createTime=CREATED, createUserName='Ada',
                             lastModifiedTime=MODIFIED, lastModifiedUserName='Alex')
    relations = row['relationships']
    relations['item']['data']['id'] = item
    if design:
        row['attributes']['extension']['type'] = 'versions:autodesk.fusion360:Design'
        row['attributes']['displayName'] = 'Gear'
        del row['attributes']['name'], relations['storage']
    identity = urlsafe_b64encode(row['id'].encode()).decode().rstrip('=')
    relations['thumbnails'] = {
        'data': {'type': 'thumbnails', 'id': identity},
        'meta': {'link': {'href': f'{PREVIEWS}{identity}/thumbnail?scopes=global'}},
    }
    return row


def listing(row, name):
    return {'type': 'items', 'id': row['relationships']['item']['data']['id'],
            'attributes': {'displayName': name, 'extension': {'type': 'items:autodesk.core:File'}},
            'relationships': {'tip': {'data': {'type': 'versions', 'id': row['id']}}}}


def formats(*extensions):
    return {'data': {'type': 'downloadFormats', 'id': 'formats-id',
                     'attributes': {'formats': [{'fileType': ext} for ext in extensions]}}}


def png(width=200):
    stream = BytesIO()
    Image.new('RGB', (width, 200), 'blue').save(stream, format='PNG')
    return stream.getvalue()


class VersionsTest(TestCase):
    def client(self, *replies):
        self.wire = Mock(side_effect=[response(r) for r in replies])
        return FusionTeam('session-token', request=self.wire)

    def test_contents_joins_only_the_referenced_tip_and_preserves_entry_identity(self):
        design, file = version(5, design=True), version(4, item='other')
        preview = design['relationships']['thumbnails']['data']['id']
        del file['attributes']['lastModifiedTime']
        file_preview = file['relationships']['thumbnails'].pop('data')['id']
        folder = {'id': 'dir', 'type': 'folders', 'attributes': {'name': 'Folder'}}
        rows = [listing(file, 'Part.STEP'), folder, listing(design, 'Gear')]
        team = self.client({'data': rows, 'included': [file, version(1), design]})
        native, directory, static = team.contents(P, F)
        self.assertEqual((native.number, native.modified, native.thumbnail), (5, MODIFIED, preview))
        self.assertEqual((static.number, static.modified, static.thumbnail), (4, CREATED, file_preview))
        self.assertEqual((directory.number, directory.modified, directory.thumbnail), (0, '', ''))
        self.assertEqual({native, static}, {Entry(ITEM, 'Gear', 'designs'), Entry('other', 'Part.STEP', 'items')})
        self.wire.assert_called_once()

    def test_incomplete_tip_keeps_defaults_and_never_uses_an_unrelated_preview(self):
        row = listing(version(3), 'Gear')
        wrong_parent = version(3, design=True)
        wrong_parent['relationships']['item']['data']['id'] = 'another'
        links_only = listing(version(1), 'Gear')
        links_only['relationships']['tip'] = {'links': {'related': {'href': '/tip'}}}
        for item, included in ((row, version(1, design=True)), (row, wrong_parent), (links_only, version(1))):
            entry, = self.client({'data': [item], 'included': [included]}).contents(P, F)
            self.assertEqual((entry.kind, entry.number, entry.modified, entry.thumbnail), ('items', 0, '', ''))

    def test_versions_follow_aps_pages_sort_numerically_and_ignore_page_overlap(self):
        old, middle, newest = (version(n, design=True) for n in (1, 2, 10))
        del old['attributes']['createUserName'], old['attributes']['lastModifiedTime']
        old['relationships'].pop('thumbnails')
        next_page = VERSIONS + '?page%5Bnumber%5D=1'
        first = {'data': [old, middle], 'links': {'next': {'href': next_page.removeprefix(API)}}}
        team = self.client(first, {'data': [newest, middle]})
        revisions = team.versions(P, ITEM)
        self.assertIsInstance(revisions, tuple)
        self.assertEqual([r.number for r in revisions], [10, 2, 1])
        preview = newest['relationships']['thumbnails']['data']['id']
        self.assertEqual(revisions[0], Revision(10, MODIFIED, newest['id'], ITEM, 'Gear', 'Ada', preview, 'designs'))
        self.assertEqual(revisions[-1], Revision(1, CREATED, old['id'], ITEM, 'Gear', 'Alex', '', 'designs'))
        self.assertEqual([call.args for call in self.wire.call_args_list], [('GET', VERSIONS), ('GET', next_page)])

    def test_versions_reject_wrong_parent_invalid_numbers_and_unsafe_next_links(self):
        invalid = version(3)
        invalid['attributes']['versionNumber'] = True
        for row in (version(1, item='other'), version(0), invalid, {'type': 'items'}):
            with self.subTest(row=row), self.assertRaises(FusionError):
                self.client({'data': [row]}).versions(P, ITEM)
        for href in ('https://other.invalid/?page=2', '/data/v1/projects/other/versions?page=2',
                     'https://[bad', VERSIONS + '?page=2#fragment'):
            with self.subTest(href=href), self.assertRaises(FusionError):
                self.client({'data': [], 'links': {'next': {'href': href}}}).versions(P, ITEM)
            self.wire.assert_called_once()

    def test_file_download_reads_the_selected_version_and_never_sends_token_to_storage(self):
        old = version(2)
        ticket = {'status': 'complete', 'url': SIGNED, 'size': len(DATA)}
        team = self.client({'data': [old, version(7)]}, {'data': old}, ticket, DATA)
        selected = team.versions(P, ITEM)[-1]
        self.assertEqual(selected.kind, 'items')
        self.assertEqual(team.revision_data(P, selected, Event()), ('.step', DATA))
        _, exact, oss, storage = self.wire.call_args_list
        self.assertEqual(exact.args, ('GET', f'{BASE}/versions/{quote(old["id"], safe="")}'))
        self.assertTrue(oss.args[1].endswith('/objects/id-for-file.step/signeds3download'))
        self.assertEqual(storage.args, ('GET', SIGNED))
        self.assertNotIn('Authorization', storage.kwargs['headers'])
        self.assertFalse(storage.kwargs['allow_redirects'])

    def test_file_download_stops_if_the_resource_does_not_match(self):
        for wrong in (version(2), version(1, item='other'), version(1, design=True),
                      dict(version(1), id='other')):
            team = self.client({'data': [version(1)]}, {'data': wrong})
            selected, = team.versions(P, ITEM)
            with self.subTest(wrong=wrong), self.assertRaises(FusionError):
                team.revision_data(P, selected, Event())
            self.assertEqual(self.wire.call_count, 2)

    def test_cancelling_during_ticket_request_stops_before_file_transfer(self):
        old, cancel = version(1), Event()

        def request(method, url, **kwargs):
            if url.endswith('/signeds3download'):
                cancel.set()
                return response({'status': 'complete', 'url': SIGNED, 'size': len(DATA)})
            self.assertTrue(url.startswith(BASE))
            return response({'data': [old] if url == VERSIONS else old})

        team = FusionTeam('session-token', request=request)
        selected, = team.versions(P, ITEM)
        with self.assertRaisesRegex(FusionError, 'cancelled'):
            team.revision_data(P, selected, cancel)

    def test_design_download_pins_formats_and_source_and_uses_actual_container(self):
        old = version(3, design=True)
        storage = {'data': {'type': 'objects', 'id': 'urn:adsk.objects:os.object:bucket/gear.f3d'},
                   'meta': {'link': {'href': SIGNED}}}
        result = {'data': [{'type': 'downloads', 'id': 'file',
                            'attributes': {'format': {'fileType': 'f3d'}},
                            'relationships': {'storage': storage,
                                              'source': {'data': {'type': 'versions', 'id': old['id']}}}}]}
        for data, suffix in ((LEAF, '.f3d'), (ARCHIVE, '.f3z')):
            with self.subTest(suffix=suffix):
                team = self.client({'data': [version(9, design=True), old]}, formats('f3d', 'f3z'), result, data)
                selected = team.versions(P, ITEM)[-1]
                self.assertEqual(team.revision_data(P, selected, Event()), (suffix, data))
                _, offered, post, storage_get = self.wire.call_args_list
                url = f'{BASE}/versions/{quote(old["id"], safe="")}/downloadFormats'
                self.assertEqual(offered.args, ('GET', url))
                self.assertEqual(post.args, ('POST', BASE + '/downloads'))
                request = post.kwargs['json']['data']
                self.assertEqual(request['relationships']['source']['data']['id'], old['id'])
                self.assertEqual(request['attributes']['format']['fileType'], 'f3z')
                self.assertNotIn('Authorization', storage_get.kwargs['headers'])

    def test_no_archive_format_or_cancellation_never_falls_back_to_tip(self):
        team = self.client({'data': [version(4, design=True)]}, formats('stl'))
        selected, = team.versions(P, ITEM)
        with self.assertRaises(FusionError):
            team.revision_data(P, selected, Event())
        cancel = Event()
        cancel.set()
        with self.assertRaisesRegex(FusionError, 'cancelled'):
            team.revision_data(P, selected, cancel)
        self.assertEqual(self.wire.call_count, 2)
        team = self.client(formats('f3d'))
        cancel.clear()
        with patch.object(team, 'archive', return_value=('f3d', LEAF)) as archive:
            self.assertEqual(team.revision_data(P, selected, cancel), ('.f3d', LEAF))
            archive.assert_called_once_with(P, selected.id, 'f3d', cancel, with_format=True)

    def test_thumbnail_only_gets_one_fixed_preview_even_if_metadata_links_elsewhere(self):
        row, picture = version(1), png()
        thumbnail = row['relationships']['thumbnails']
        thumbnail['meta']['link']['href'] = 'https://example.invalid/anything?secret=private'
        team = self.client({'data': [row]}, picture)
        selected, = team.versions(P, ITEM)
        self.assertEqual(team.thumbnail(selected.thumbnail), picture)
        request = self.wire.call_args
        self.assertEqual(self.wire.call_count, 2)
        self.assertEqual(request.args, ('GET', API + PREVIEWS + thumbnail['data']['id']
                                        + '/thumbnail?width=200&height=200'))
        self.assertFalse(request.kwargs['allow_redirects'])
        self.assertEqual(request.kwargs['headers']['Authorization'], 'Bearer session-token')
        del thumbnail['data']
        self.assertEqual(self.client({'data': [row]}).versions(P, ITEM)[0].thumbnail, '')

    def test_derivative_id_can_identify_a_thumbnail_without_a_manifest_request(self):
        row = version(4)
        identity = row['relationships'].pop('thumbnails')['data']['id']
        row['relationships']['derivatives'] = {'data': {'type': 'derivatives', 'id': identity}}
        selected, = self.client({'data': [row]}).versions(P, ITEM)
        self.assertEqual(selected.thumbnail, identity)
        self.wire.assert_called_once()

    def test_thumbnail_rejects_urls_redirects_non_images_and_large_responses(self):
        team = self.client()
        for invalid in ('', None, SIGNED, API + PREVIEWS + 'id/thumbnail', '../path', 'a%2fb', 'x?a=b', 'x' * 2049):
            with self.subTest(value=invalid), self.assertRaises(FusionError):
                team.thumbnail(invalid)
        self.wire.assert_not_called()
        for invalid in (302, 404, b'not an image', png(401)):
            with self.assertRaises(FusionError):
                self.client(invalid).thumbnail('resource')
            self.wire.assert_called_once()
        wire = Mock(side_effect=[response(401), response(png() + bytes(1024 * 1024))])
        team = FusionTeam(Mock(side_effect=['stale', 'new']), request=wire)
        with self.assertRaisesRegex(FusionError, 'size limit'):
            team.thumbnail('resource')
        self.assertEqual(wire.call_count, 2)
