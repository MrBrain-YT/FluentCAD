"""Exercise the double-click worker with real Fusion Team requests routed in memory."""
from io import BytesIO
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import quote
from zipfile import ZipFile

from UI.model import fusion_documents
from UI.model.fusion_team import Entry, FusionError, FusionTeam
from test_fusion_team import F, ITEM, P, SIGNED, response


API = 'https://developer.api.autodesk.com'
BASE = f'{API}/data/v1/projects/{P}'
DESIGN = Entry(ITEM, 'Gear', 'designs')
REVISION = 'urn:adsk.wipprod:fs.file:vf.gear?version=7'

def container(**entries):
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        for member, data in entries.items():
            archive.writestr(member, data)
    return stream.getvalue()


LEAF = container(**{'Manifest.dat': b'fixture'})
ARCHIVE = container(**{'Manifest.json': '{}', 'DesignDescription.json': '{}', 'gear.f3d': LEAF})


def download(source=REVISION):
    storage = {'type': 'objects', 'id': 'urn:adsk.objects:os.object:bucket/gear.f3z'}
    return response({'data': {
        'type': 'downloads', 'id': 'gear', 'attributes': {'format': {'fileType': 'f3z'}},
        'relationships': {'source': {'data': {'type': 'versions', 'id': source}}, 'storage': {'data': storage}},
    }})


class NativeArchiveWireTest(TestCase):
    def setUp(self):
        self.cancel = Event()
        self.account = object()
        self.decode = self.enterContext(patch.object(fusion_documents, '_archive', return_value=(('gear',), False, ())))
        self.ticket = response({'status': 'complete', 'url': SIGNED, 'size': len(ARCHIVE)})

    def open_design(self, *replies):
        tip = {'data': {'type': 'versions', 'id': REVISION,
               'attributes': {'extension': {'type': 'versions:autodesk.fusion360:Design'}},
               'relationships': {'item': {'data': {'type': 'items', 'id': DESIGN.id}}}}}
        formats = {'data': {'type': 'downloadFormats',
                   'attributes': {'formats': [{'fileType': 'f3d'}, {'fileType': 'f3z'}]}}}
        self.wire = Mock(side_effect=[response(tip), response(formats), *replies])
        team = FusionTeam('offline', request=self.wire)
        return fusion_documents.open_entry(team, P, F, DESIGN, self.account, self.cancel)

    def test_f3z_offer_can_produce_a_single_f3d_without_source(self):
        # Shape of the response to a standalone Fusion Team design. Neither
        # the job nor the final archive is a JSON singleton on this endpoint.
        job = response({'data': [{'type': 'jobs', 'id': 'build', 'attributes': {'status': 'finished'}}]})
        job.status_code = 202
        file = {'type': 'objects', 'id': 'urn:adsk.objects:os.object:bucket/gear%20GT2%20ID5.f3d'}
        ready = response({'data': [{
            'type': 'downloads', 'id': 'build', 'attributes': {'format': {'fileType': 'f3d'}},
            'relationships': {'storage': {'data': file}},
        }]})
        with patch.object(self.cancel, 'wait', return_value=False):
            self.open_design(job, ready, response({'status': 'complete', 'url': SIGNED, 'size': len(LEAF)}),
                             response(LEAF))
        self.assertEqual(self.wire.call_args_list[3].args, ('GET', BASE + '/jobs/build'))
        self.assertEqual(self.wire.call_args_list[4].args, ('GET', API +
                         '/oss/v2/buckets/bucket/objects/gear%20GT2%20ID5.f3d/signeds3download'))
        self.decode.assert_called_once_with(LEAF, '.f3d', self.cancel, None)

    def test_finished_job_with_signed_cdn_link_and_wrapped_f3d(self):
        job = response({'data': [{'type': 'jobs', 'id': 'build', 'attributes': {'status': 'finished'}}]})
        job.status_code = 202
        redirect = response(303)
        redirect.headers['Location'] = BASE + '/downloads/build'
        url = 'https://cdn.us.oss.api.autodesk.com/archive?response-content-disposition=attachment'
        storage = {'data': {'type': 'objects', 'id': 'urn:adsk.objects:os.object:bucket/%27gear%27.f3d'},
                   'meta': {'link': {'href': url}}}
        ready = response({'data': [{
            'type': 'downloads', 'id': 'build', 'attributes': {'format': {'fileType': 'f3d'}},
            'relationships': {'storage': storage},
        }]})
        with patch.object(self.cancel, 'wait', return_value=False):
            self.open_design(job, redirect, ready, response(ARCHIVE))
        self.decode.assert_called_once_with(ARCHIVE, '.f3z', self.cancel, None)
        self.assertEqual(self.wire.call_args.args, ('GET', url))
        self.assertNotIn('Authorization', self.wire.call_args.kwargs['headers'])
        self.assertFalse(self.wire.call_args.kwargs['allow_redirects'])

    def test_unrelated_job_or_unsupported_output_cannot_be_downloaded(self):
        job = {'type': 'jobs', 'id': 'build', 'attributes': {'status': 'finished'}}
        for identity, fmt, key in [('other', 'f3d', 'gear.f3d'), ('build', 'pdf', 'gear.pdf'),
                                   ('build', 'f3d', '%2e%2e'), ('build', 'f3d', 'gear%0a.f3d')]:
            storage = {'type': 'objects', 'id': 'urn:adsk.objects:os.object:bucket/' + key}
            result = {'type': 'downloads', 'id': identity, 'attributes': {'format': {'fileType': fmt}},
                      'relationships': {'storage': {'data': storage}}}
            with self.subTest(identity=identity, fmt=fmt, key=key), patch.object(
                    self.cancel, 'wait', return_value=False), self.assertRaises(FusionError):
                self.open_design(response({'data': [job]}), response({'data': [result]}))
            self.assertEqual(self.wire.call_count, 4)
        self.decode.assert_not_called()

    def test_empty_or_ambiguous_job_list_does_not_select_an_arbitrary_result(self):
        one = {'type': 'jobs', 'id': 'first', 'attributes': {'status': 'queued'}}
        for rows in ([], [one, dict(one, id='other')], [None]):
            with self.subTest(count=len(rows)), self.assertRaises(FusionError):
                self.open_design(response({'data': rows}))
            self.assertEqual(self.wire.call_count, 3)
        self.decode.assert_not_called()

    def test_open_prefers_assembly_and_decodes_only_the_signed_download(self):
        opened = self.open_design(download(), self.ticket, response(ARCHIVE))
        tip, formats, post, ticket, storage = self.wire.call_args_list
        self.assertEqual(tip.args, ('GET', f'{BASE}/items/{quote(DESIGN.id, safe="")}/tip'))
        self.assertEqual(formats.args, ('GET', f'{BASE}/versions/{quote(REVISION, safe="")}/downloadFormats'))
        self.assertEqual(post.args, ('POST', BASE + '/downloads'))
        data = post.kwargs['json']['data']
        self.assertEqual(data['relationships']['source']['data']['id'], REVISION)
        self.assertEqual(data['attributes']['format']['fileType'], 'f3z')
        self.assertEqual(ticket.args, ('GET', API + '/oss/v2/buckets/bucket/objects/gear.f3z/signeds3download'))
        self.assertEqual(ticket.kwargs['headers']['Authorization'], 'Bearer offline')
        self.assertEqual(storage.args, ('GET', SIGNED))
        self.assertNotIn('authorization', {key.lower() for key in storage.kwargs['headers']})
        self.decode.assert_called_once_with(ARCHIVE, '.f3z', self.cancel, None)
        self.assertEqual(opened.snapshot, ('gear',))
        self.assertEqual(opened.link, fusion_documents.CloudFile(P, F, DESIGN.id, 'Gear.fcad', None, self.account))

    def test_other_revision_stops_before_storage(self):
        with self.assertRaises(FusionError):
            self.open_design(download('urn:adsk.wipprod:fs.file:vf.gear?version=8'))
        self.assertEqual(self.wire.call_args.args, ('POST', BASE + '/downloads'))
        self.decode.assert_not_called()

    def test_job_cannot_redirect_to_another_project_on_the_same_host(self):
        job = response({'data': {'type': 'jobs', 'id': 'build', 'attributes': {'status': 'queued'}}})
        job.status_code = 202
        redirect = response(303)
        redirect.headers['Location'] = '/data/v1/projects/a.other/downloads/gear'
        with self.assertRaises(FusionError):
            self.open_design(job, redirect)
        self.assertEqual(self.wire.call_args.args, ('GET', BASE + '/jobs/build'))
        self.assertFalse(self.wire.call_args.kwargs['allow_redirects'])
        self.decode.assert_not_called()

    def test_signed_storage_redirect_is_not_followed(self):
        redirect = response(302)
        redirect.headers['Location'] = 'https://other.invalid/gear.f3z'
        with self.assertRaises(FusionError):
            self.open_design(download(), self.ticket, redirect)
        self.assertEqual(self.wire.call_args.args, ('GET', SIGNED))
        self.assertFalse(self.wire.call_args.kwargs['allow_redirects'])
        self.decode.assert_not_called()
