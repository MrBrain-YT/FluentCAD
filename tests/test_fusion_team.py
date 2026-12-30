"""Exercise the actual APS wire payloads without an account or a network."""
import json
from hashlib import sha1
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import requests

from UI.model.fusion_team import Conflict, Entry, FusionError, FusionTeam, Version
from UI.model.fusion_sync import Binding, apply_review, digest, review


OBJECT = 'urn:adsk.objects:os.object:wip.dm.prod/id-for-file.step'
PREVIOUS = 'urn:adsk.objects:os.object:wip.dm.prod/previous.step'
SIGNED = 'https://storage.s3.amazonaws.com/test?signature=temporary'
ITEM = 'urn:adsk.wipprod:dm.lineage:abc'
P = 'a.project'
F = 'urn:folder:x'
DATA = b'CAD bytes'


def tip(number=1, storage=OBJECT):
    return {'data': {'id': f'v{number}', 'type': 'versions',
            'attributes': {'name': 'file.step', 'versionNumber': number,
                           'extension': {'type': 'versions:autodesk.core:File'}},
            'relationships': {'storage': {'data': {'type': 'objects', 'id': storage}},
                              'item': {'data': {'type': 'items', 'id': ITEM}}}}}


def transfer():
    return [{'data': {'type': 'objects', 'id': OBJECT}}, {'urls': [SIGNED], 'uploadKey': 'one'},
            b'', {'objectId': OBJECT, 'size': len(DATA)}]


def response(body):
    result = requests.Response()
    result.status_code = body if isinstance(body, int) else 200
    result._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    result._content_consumed = True
    return result


class TeamTest(TestCase):
    def test_only_the_item_linked_to_the_native_version_is_a_design(self):
        def file(identity):
            return {'type': 'items', 'id': identity, 'attributes': {'displayName': identity + '.f3d',
                    'extension': {'type': 'items:autodesk.core:File'}},
                    'relationships': {'tip': {'data': {'id': 'tip-' + identity, 'type': 'versions'}}}}
        version = {'type': 'versions', 'id': 'tip-assembly',
                   'attributes': {'extension': {'type': 'versions:autodesk.fusion360:Design'}}}
        first = {'data': [file('assembly'), file('static')], 'included': [version],
                 'links': {'next': {'href': f'/data/v1/projects/{P}/folders/{F}/contents?page=2'}}}
        team = self.client(first, {'data': []})
        self.assertEqual(team.contents(P, F), (Entry('assembly', 'assembly.f3d', 'designs'),
                                               Entry('static', 'static.f3d', 'items')))
        self.assertIn('urn%3Afolder%3Ax/contents?page=2', self.wire.call_args.args[1])

    def test_native_f3z_conversion_is_scoped_to_selected_version_and_project(self):
        design = tip()
        design['data']['attributes']['extension']['type'] = 'versions:autodesk.fusion360:Design'
        formats = {'data': {'type': 'downloadFormats',
                   'attributes': {'formats': [{'fileType': 'f3z'}, {'fileType': 'stl'}]}}}
        job = response({'data': {'type': 'jobs', 'id': 'job', 'attributes': {'status': 'queued'}}})
        job.status_code = 202
        redirect = response(303)
        redirect.headers['Location'] = f'/data/v1/projects/{P}/downloads/archive'
        archive = {'data': {'type': 'downloads', 'id': 'archive', 'attributes': {'format': {'fileType': 'f3z'}},
                   'relationships': {'source': {'data': {'type': 'versions', 'id': 'v1'}},
                                     'storage': {'data': {'type': 'objects', 'id': OBJECT}}}}}
        ticket = {'status': 'complete', 'url': SIGNED, 'size': len(DATA)}
        wire = Mock(side_effect=[response(design), response(formats), job, redirect, response(archive),
                                 response(ticket), response(DATA)])
        team = FusionTeam('session', request=wire)
        version, offered = team.archive_formats(P, ITEM)
        self.assertEqual(offered, ('f3z',))
        cancel = Mock()
        cancel.wait.return_value = cancel.is_set.return_value = False
        self.assertEqual(team.archive(P, version, offered[0], cancel), DATA)
        post = wire.call_args_list[2].kwargs['json']['data']
        self.assertEqual(post['relationships']['source']['data']['id'], 'v1')
        self.assertEqual(post['attributes']['format']['fileType'], 'f3z')
        self.assertNotIn('Authorization', wire.call_args.kwargs['headers'])
        redirect.headers['Location'] = 'https://other.invalid/downloads/archive'
        wire.side_effect = [job, redirect]
        with self.assertRaises(FusionError):
            team.archive(P, version, 'f3z', cancel)
        wire.side_effect = [job]
        cancel.wait.return_value = True
        with self.assertRaisesRegex(FusionError, 'cancelled'):
            team.archive(P, version, 'f3z', cancel)

    def client(self, *replies):
        self.wire = Mock(side_effect=[response(r) for r in replies])
        return FusionTeam('session-token', request=self.wire)

    def test_project_navigation_filters_hubs_and_only_opens_autodesk_links(self):
        def hub(kind):
            return {'id': 'h', 'type': 'hubs', 'attributes': {'name': 'Team', 'extension': {'type': kind}}}

        def project(url):
            return {'data': {'id': P, 'type': 'projects', 'attributes': {'name': 'Test'},
                    'links': {'webView': {'href': url}},
                    'relationships': {'rootFolder': {'data': {'type': 'folders', 'id': F}}}}}
        web = 'https://myhub.autodesk360.com/g/projects/p'
        team = self.client({'data': [hub('hubs:autodesk.core:Hub'), hub('hubs:autodesk.bim360:Account')]},
                           {'data': [{'type': 'projects', 'id': P, 'attributes': {'name': 'Test'}}]},
                           project(web), project('https://myhub.autodesk360.com@other.example'))
        self.assertEqual(team.hubs(), (Entry('h', 'Team', 'hubs'),))
        self.assertEqual(team.projects('h')[0].id, P)
        self.assertEqual(team.project('h', P).web, web)
        self.assertEqual(team.project('h', P).web, '')

    def test_project_metadata_is_scoped_to_the_hub_and_web_view_belongs_to_the_resource(self):
        url = 'https://myhub.autodesk360.com/g/projects/p'
        extension = {'type': 'projects:autodesk.core:Project', 'version': '1.0', 'data': {}}
        project = {'type': 'projects', 'id': P, 'attributes': {'name': 'Example', 'scopes': ['global'],
                   'extension': extension}, 'links': {'webView': {'href': url}},
                   'relationships': {'hub': {'data': {'type': 'hubs', 'id': 'h'}},
                                     'rootFolder': {'data': {'type': 'folders', 'id': F}}}}
        payload = {'data': project, 'links': {'webView': {'href': 'https://other.autodesk.com/'}}}
        info = self.client(payload).project('h', P)
        self.assertEqual((info.hub, info.id, info.root, info.scopes), ('h', P, F, ('global',)))
        self.assertEqual((info.web, info.extension, info.project_type), (url, extension['type'], ''))
        extension['data'] = {'projectType': 'BIM360'}
        self.assertEqual(self.client(payload).project('h', P).project_type, 'BIM360')
        with self.assertRaises(FusionError):
            self.client(payload).project('other', P)
        for invalid in (url, None, {'href': 'https://user@myhub.autodesk.com/'},
                        {'href': 'http://myhub.autodesk360.com/'}, {'href': 'https://a.autodesk.com:4430/'},
                        {'href': 'https://myhub.autodesk360.com.invalid/'}, {'href': 'https://a..autodesk.com/'},
                        {'href': 'https://evil.invalid\\@myhub.autodesk360.com/'}, {'href': 'file:///local'},
                        {'href': 'https://a.autodesk.com/\n'}, {'href': 10}):
            project['links']['webView'] = invalid
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client(payload).project('h', P).web, '')

    def test_folder_link_and_tip_modified_time_are_optional(self):
        url = 'https://myhub.autodesk360.com/g/folders/a'
        folder = {'id': 'f', 'type': 'folders', 'attributes': {'name': 'Folder'},
                  'links': {'webView': {'href': url}}}
        modified = '2025-01-02T03:04:05Z'
        item = tip()
        item['data']['attributes']['lastModifiedTime'] = modified
        team = self.client({'data': [folder]}, item, tip())
        self.assertEqual(team.contents(P, F), (Entry('f', 'Folder', 'folders', url),))
        self.assertEqual(team.tip(P, ITEM).modified, modified)
        self.assertEqual(team.tip(P, ITEM).modified, '')

    def test_pagination_never_forwards_a_token_to_another_origin(self):
        first = {'data': [], 'links': {'next': {'href': '?page[number]=2'}}}
        second = {'data': [{'type': 'folders', 'id': 'f', 'attributes': {'name': 'Parts'}}]}
        self.assertEqual(self.client(first, second).contents(P, F)[0].name, 'Parts')
        self.assertIn('urn%3Afolder%3Ax/contents?page', self.wire.call_args.args[1])
        for url in ('https://other.invalid/', '/project/v1/hubs', '?page[number]=2'):
            bad = {'data': [], 'links': {'next': {'href': url}}}
            with self.assertRaises(FusionError):
                self.client(bad, bad).contents(P, F)

    def test_new_file_upload_completion_tip_and_readback(self):
        created = {'data': {'type': 'items', 'id': ITEM,
                   'relationships': {'tip': {'data': {'type': 'versions', 'id': 'v1'}}}}}
        ticket = {'status': 'complete', 'url': SIGNED, 'size': len(DATA), 'sha1': sha1(DATA).hexdigest()}
        team = self.client(*transfer(), created, tip(), ticket, DATA)
        version = team.publish(P, F, 'file.step', DATA)
        self.assertEqual(team.download(version), DATA)
        calls = self.wire.call_args_list
        self.assertEqual([c.args[0] for c in calls], ['POST', 'GET', 'PUT', 'POST', 'POST', 'GET', 'GET', 'GET'])
        self.assertEqual(calls[0].kwargs['json']['data']['relationships']['target']['data']['id'], F)
        self.assertEqual(calls[2].kwargs['data'], DATA)
        self.assertEqual(calls[3].kwargs['json'], {'uploadKey': 'one'})
        self.assertEqual(calls[4].kwargs['json']['included'][0]['relationships']['storage']['data']['id'], OBJECT)
        for i, call in enumerate(calls):
            self.assertFalse(call.kwargs['allow_redirects'])
            if i in (2, 7):
                self.assertEqual(call.args[1], SIGNED)
                self.assertNotIn('Authorization', call.kwargs['headers'])
            else:
                self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer session-token')

    def test_append_version_and_detect_concurrent_changes(self):
        old = Version(ITEM, 'v1', 1, 'file.step', PREVIOUS)
        first = tip(storage=PREVIOUS)
        ack = {'data': {'type': 'versions', 'id': 'v2'}}
        team = self.client(first, *transfer(), first, ack, tip(2))
        self.assertEqual(team.publish(P, F, old.name, DATA, old).number, 2)
        post = self.wire.call_args_list[-2]
        self.assertTrue(post.args[1].endswith('/versions'))
        self.assertEqual(post.kwargs['json']['data']['relationships']['item']['data']['id'], ITEM)
        for replies in ([tip(2)], [first, *transfer(), tip(2)], [first, *transfer(), first, ack, tip(3)]):
            with self.assertRaises(Conflict):
                self.client(*replies).publish(P, F, old.name, DATA, old)
            self.assertEqual(self.wire.call_count, len(replies))

    def test_reused_storage_or_bad_completion_cannot_publish(self):
        old = Version(ITEM, 'v1', 1, 'file.step', OBJECT)
        team = self.client(tip(), transfer()[0])
        with self.assertRaises(Conflict):
            team.publish(P, F, old.name, DATA, old)
        self.assertEqual(self.wire.call_count, 2)
        responses = transfer()
        responses[-1]['sha1'] = 'wrong'
        team = self.client(*responses)
        with self.assertRaises(FusionError):
            team.publish(P, F, old.name, DATA)
        self.assertTrue(self.wire.call_args.args[1].endswith('/signeds3upload'))

    def test_conflict_push_rechecks_local_data_between_oss_upload_and_versions_post(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / 'file.step'
            path.write_bytes(DATA)
            binding = Binding(P, ITEM, str(path), 'v1', digest(b'base'))
            second = tip(2, PREVIOUS)
            ticket = {'status': 'complete', 'url': SIGNED, 'size': 5}
            replies = iter([second, ticket, b'cloud', second,  # preview
                            second, ticket, b'cloud', second,  # verify
                            second, *transfer(), second])      # upload and recheck

            def request(method, url, **kwargs):
                if method == 'PUT':
                    self.assertNotIn('Authorization', kwargs['headers'])
                    path.write_bytes(b'changed while uploading')
                return response(next(replies))

            wire = Mock(side_effect=request)
            team = FusionTeam('test-session', request=wire)
            plan = review(team, P, F, path, item=ITEM, binding=binding, allow_conflict=True)
            with self.assertRaisesRegex(Conflict, 'Local changes'):
                apply_review(team, plan, resolution='push')
            self.assertTrue(wire.call_args.args[1].endswith('/tip'))
            self.assertFalse(any(c.args[1].endswith('/versions') for c in wire.call_args_list))
            self.assertEqual(path.read_bytes(), b'changed while uploading')
            backup, = path.parent.glob('*.before-sync-*')
            self.assertEqual(backup.read_bytes(), b'cloud')

    def test_redirects_untrusted_signed_hosts_and_unverified_bytes_fail_closed(self):
        remote = Version(ITEM, 'v1', 1, 'file.step', OBJECT)
        for url in ('http://storage.s3.amazonaws.com/', 'https://other.example', 'https://notamazonaws.com'):
            with self.assertRaises(FusionError):
                self.client({'status': 'complete', 'url': url, 'size': 1}).download(remote)
            self.assertEqual(self.wire.call_count, 1)
        with self.assertRaises(FusionError):
            self.client({'status': 'complete', 'url': SIGNED, 'size': 1, 'sha1': 'wrong'}, b'x').download(remote)
        for code in (302, 401, 403, 429, 500):
            with self.assertRaises(FusionError):
                self.client(code).hubs()
        team = FusionTeam('session', request=Mock(side_effect=requests.ConnectionError(SIGNED)))
        with self.assertRaises(FusionError) as failure:
            team.hubs()
        self.assertNotIn(SIGNED, str(failure.exception))
