"""Remote v1 folder snapshots and row-independent sharing deep links."""
import base64
from email.message import Message
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


APP = Path(__file__).parents[1] / 'apps/publish'
OWNER = 'owner@example.test'


class PublishFolderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.share = self.root / 'share'
        self.folder = self.share / 'slides/example'
        self.folder.mkdir(parents=True)
        self.original = {
            'index.html': b'<title>Deck</title><link href="css/main.css"><script src="js/app.js"></script>',
            'css/main.css': b'body{background:url(../img/a.png)}\r\n',
            'js/app.js': b'console.log("original");\r\n',
            'img/a.png': b'\x89PNG\x00\xff',
            'nested/page.html': b'<!doctype html><title>Nested</title>\xff',
        }
        for name, data in self.original.items():
            target = self.folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        context = patch.dict('os.environ', {
            'STATIONDESK_SHARE': str(self.share), 'STATIONDESK_OWNER': OWNER,
            'STATIONDESK_ROOT': str(self.root), 'STATIONDESK_FQDN': '',
            'STATIONDESK_PUBLISH_PUBLIC_MODE': 'remote',
            'STATIONDESK_PUBLISH_INGEST_URL': 'https://ingest.example.test',
            'STATIONDESK_PUBLISH_TOKEN': 'test-token',
            'STATIONDESK_PUBLISH_BASE_URL': 'https://docs.example.test',
            'STATIONDESK_PUBLISH_FUNNEL_PORT': '',
        })
        context.start()
        self.addCleanup(context.stop)
        spec = importlib.util.spec_from_file_location('publish_folders', APP / 'server.py')
        self.app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.app)
        self.sent, self.items = [], []
        self.app._ingest = self.ingest

    def ingest(self, method, endpoint, body=None, timeout=20):
        if endpoint == '/health':
            return {'ok': True, 'public_contract': {
                'supported_versions': ['0', '1'], 'modes': ['open', 'gated']}}
        if endpoint.startswith('/list'):
            return {'ok': True, 'items': [dict(item) for item in self.items]}
        self.sent.append((endpoint, body))
        if endpoint != '/ingest':
            return {'ok': True}
        prefix = '/g' if body['mode'] == 'gated' else ''
        return {'ok': True, 'result': {
            'slug': body['slug'], 'expiry': 1900000000, 'ttl_hours': body['ttl_hours'],
            'url': f'https://receiver.example.test{prefix}/{body["slug"]}/'}}

    def request(self, path):
        handler = object.__new__(self.app.Handler)
        handler.path = path
        handler.headers = Message()
        handler.headers['Tailscale-User-Login'] = OWNER
        replies = []
        handler._json = lambda *args: replies.append(args)
        handler.do_GET()
        return replies[0]

    def publish(self, name='slides/example', **kwargs):
        return self.app.publish_public(name, 168, OWNER, **kwargs)

    def test_remote_tree_bytes_and_paths_are_unchanged_and_hidden_files_excluded(self):
        for name in ('.secret', 'nested/.private', '.git/config'):
            target = self.folder / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b'PRIVATE')
        with patch.object(self.app, 'bundle_single_file', side_effect=AssertionError('transformed')), \
                patch.object(self.app, 'build_bundle_files', side_effect=AssertionError('transformed')), \
                patch.object(self.app, 'add_attachments', side_effect=AssertionError('transformed')), \
                patch.object(self.app, 'with_site_icon', side_effect=AssertionError('transformed')):
            ok, result = self.publish('slides/example/')
        self.assertTrue(ok, result)
        endpoint, payload = self.sent[-1]
        self.assertEqual('/ingest', endpoint)
        self.assertEqual(self.original, {name: base64.b64decode(data) for name, data in payload['files'].items()})
        self.assertEqual(('1', 'open', OWNER, 'slides/example', 168),
                         tuple(payload[key] for key in ('contract_version', 'mode', 'owner', 'src', 'ttl_hours')))
        self.assertNotIn('html_b64', payload)
        self.assertEqual([], result['attachments'])

    def test_file_and_directory_symlinks_outside_folder_are_rejected(self):
        outside = self.share / 'outside'
        outside.mkdir()
        (outside / 'secret').write_bytes(b'SECRET')
        for name, target in (('escape', outside / 'secret'), ('dir', outside),
                             ('.hidden-link', outside / 'secret')):
            with self.subTest(name=name):
                link = self.folder / name
                link.symlink_to(target)
                ok, error = self.publish()
                self.assertFalse(ok)
                self.assertIn('escapes publish folder', error)
                self.assertIn(name, error)
                self.assertEqual([], self.sent)
                link.unlink()

    def test_internal_symlinks_keep_alias_paths_and_bytes(self):
        (self.folder / 'alias.png').symlink_to('img/a.png')
        (self.folder / 'alias-dir').symlink_to('nested', target_is_directory=True)
        ok, result = self.publish()
        self.assertTrue(ok, result)
        files = self.sent[-1][1]['files']
        self.assertEqual(self.original['img/a.png'], base64.b64decode(files['alias.png']))
        self.assertEqual(self.original['nested/page.html'], base64.b64decode(files['alias-dir/page.html']))

    def test_symlink_cycle_is_an_error(self):
        (self.folder / 'loop').symlink_to('.', target_is_directory=True)
        ok, error = self.publish()
        self.assertFalse(ok)
        self.assertIn('cycle', error)
        self.assertEqual([], self.sent)

    def test_local_and_legacy_targets_reject_folder_before_ingest_or_funnel(self):
        for mode in ('local', 'remote'):
            with self.subTest(mode=mode), patch.object(self.app, 'PUBLIC_MODE', mode), \
                    patch.object(self.app, 'remote_supports', return_value=False), \
                    patch.object(self.app, 'FUNNEL_PORT', '10000'), \
                    patch.object(self.app, 'set_funnel') as funnel:
                ok, error = self.publish()
                self.assertFalse(ok)
                self.assertIn('folder publish needs a remote v1 target', error)
                funnel.assert_not_called()
                self.assertEqual([], self.sent)

    def test_missing_entry_root_traversal_and_outside_folder_are_rejected(self):
        (self.folder / 'index.html').unlink()
        ok, error = self.publish()
        self.assertFalse(ok)
        self.assertIn('requires index.html', error)
        (self.share / 'outside').symlink_to(self.root, target_is_directory=True)
        for name in ('.', './', '/', 'slides/..', '../', 'outside', str(self.folder)):
            with self.subTest(name=name):
                ok, error = self.publish(name)
                self.assertFalse(ok, error)
        self.assertEqual([], self.sent)

    def test_symlink_name_in_share_publishes_the_private_folder_it_points_to(self):
        # Slides: ~/slides/<id> stays private; slides/<id> in the share is the owner's link.
        private = self.root / 'home/slides/deck'
        shutil.copytree(self.folder, private)
        (self.share / 'slides/linked').symlink_to(private, target_is_directory=True)
        ok, result = self.publish('slides/linked')
        self.assertTrue(ok, result)
        endpoint, payload = self.sent[-1]
        self.assertEqual(self.original, {name: base64.b64decode(data) for name, data in payload['files'].items()})
        self.assertEqual('slides/linked', payload['src'])
        self.assertEqual((200, {'ok': True, 'name': 'slides/linked'}),
                         self.request('/publish/api/share-target?name=slides%2Flinked'))
        # Inside the linked folder nothing may reach out of it.
        (self.root / 'home/secret.txt').write_text('PRIVATE')
        (private / 'leak.txt').symlink_to(self.root / 'home/secret.txt')
        ok, error = self.publish('slides/linked')
        self.assertFalse(ok)
        self.assertIn('escapes publish folder', error)
        # A link to an ancestor of the share would publish the share itself.
        (self.share / 'slides/up').symlink_to(self.root, target_is_directory=True)
        ok, error = self.publish('slides/up')
        self.assertFalse(ok)
        self.assertIn('contain it', error)

    def test_remote_contract_limits_fail_with_reason(self):
        for constant, limit, reason in (
                ('MAX_BUNDLE_FILES', 4, 'too many files'),
                ('MAX_BUNDLE_MEMBER_BYTES', 4, 'per-file limit'),
                ('MAX_BUNDLE_TOTAL_BYTES', 4, 'total size exceeds limit')):
            with self.subTest(constant=constant), patch.object(self.app, constant, limit):
                ok, error = self.publish()
                self.assertFalse(ok)
                self.assertIn(reason, error)
                self.assertEqual([], self.sent)

    def test_remote_v1_list_reports_actual_gate_capability(self):
        self.assertFalse(self.app.GATED_ENABLED)
        status, payload = self.request('/publish/api/list')
        self.assertEqual(200, status)
        self.assertTrue(payload['gated_enabled'])
        self.assertEqual('', payload['gated_disabled_reason'])
        self.app._REMOTE_CONTRACT = {'versions': ['0'], 'modes': ['open']}
        self.assertFalse(self.request('/publish/api/list')[1]['gated_enabled'])
        self.assertIn('does not offer gated', self.request('/publish/api/list')[1]['gated_disabled_reason'])

    def test_remote_gate_uses_receiver_result_url_and_list_gate_path_and_reuses_slug(self):
        self.items = [{'slug': 'existing-abc123', 'src': 'slides/example', 'mode': 'gated',
                       'expiry': 1900000000, 'expired': False}]
        ok, result = self.publish(mode='gated', password='test password')
        self.assertTrue(ok, result)
        self.assertEqual('https://receiver.example.test/g/existing-abc123/', result['url'])
        self.assertEqual({'type': 'password', 'password': 'test password'}, self.sent[-1][1]['gate'])
        self.assertEqual('https://docs.example.test/g/existing-abc123/', self.app.public_list(OWNER)['items'][0]['url'])
        self.assertTrue(self.app.public_revoke(result['slug'], OWNER)['ok'])
        self.assertEqual(('/revoke', {'slug': result['slug'], 'owner': OWNER}), self.sent[-1])

    def test_remote_html_gate_also_uses_receiver_url(self):
        (self.share / 'doc.html').write_text('<title>Document</title>')
        ok, result = self.publish('doc.html', mode='gated', password='test password')
        self.assertTrue(ok, result)
        self.assertEqual(f'https://receiver.example.test/g/{result["slug"]}/', result['url'])

    def test_deep_link_target_resolves_without_a_first_page_row(self):
        self.assertNotIn('slides/example', [item['name'] for item in self.app.list_items()])
        self.assertEqual((200, {'ok': True, 'name': 'slides/example'}),
                         self.request('/publish/api/share-target?name=slides%2Fexample%2F'))
        (self.share / 'doc.html').write_text('<title>Document</title>')
        self.assertEqual(200, self.request('/publish/api/share-target?name=doc.html')[0])
        for name in ('missing', 'slides/missing', '../outside', '.'):
            self.assertEqual(404, self.request('/publish/api/share-target?name=' + name)[0])
        self.assertEqual(400, self.request('/publish/api/share-target')[0])

    @unittest.skipUnless(shutil.which('node'), 'node required for web JavaScript regression')
    def test_deep_link_javascript_opens_centered_popover_and_shows_existing_gate(self):
        script = r'''
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const html = fs.readFileSync(process.argv[2], 'utf8');
const el = { hidden: true, dataset: {}, style: {}, offsetWidth: 380, offsetHeight: 300 };
const calls = [], errors = [];
const state = { publicListState: 'loading', pubBySrc: {}, items: [], publicMode: 'remote',
  gatedEnabled: true, indexing: { available: false, reason: 'remote' } };
const ctx = { state, pop: null, URLSearchParams, Promise, Date, Math,
  window: { innerHeight: 800 }, document: { documentElement: { clientWidth: 1200 } },
  CSS: { escape: s => s }, $: s => s === '#pop' ? el : null, esc: String,
  snapAt: () => 0, relTime: () => 'earlier', toast: s => errors.push(s),
  apiGet: async url => { calls.push(url); return { ok: true, name: 'slides/덱 #1' }; } };
vm.createContext(ctx);
vm.runInContext(html.slice(html.indexOf('function popPub('), html.indexOf('function menuHTML(')), ctx);
vm.runInContext(html.slice(html.indexOf('function shareHTML('), html.indexOf('function popDone(')), ctx);
await ctx.openShareDeepLink('?unrelated=1');
assert.equal(calls.length, 0);
await ctx.openShareDeepLink('?share=slides%2F%EB%8D%B1%20%231');
assert.equal(calls[0], '/publish/api/share-target?name=slides%2F%EB%8D%B1%20%231');
assert.equal(ctx.pop.name, 'slides/덱 #1');
assert.equal(el.hidden, false);
assert.equal(el.style.position, 'fixed');
assert.equal(el.style.left, '410px');
assert.equal(el.style.top, '250px');
assert.match(el.innerHTML, /Checking public status/);
state.pubBySrc[ctx.pop.name] = { mode: 'gated', expiry: 1900000000, url: 'https://docs.test/g/deck-abc123/' };
state.publicListState = 'ready';
ctx.renderPop();
assert.match(el.innerHTML, /https:\/\/docs.test\/g\/deck-abc123\//);
assert.match(el.innerHTML, /Link expires/);
assert.match(el.innerHTML, /data-pa="unpublish"/);
assert.doesNotMatch(el.innerHTML, /data-pm="pw"[^>]*disabled/);
state.pubBySrc[ctx.pop.name] = { mode: 'open', expiry: 1900000000, url: 'https://docs.test/deck-abc123/' };
ctx.snapAt = () => 1850000000;
ctx.renderPop();
// A folder always offers Update, even when no file looks newer than the snapshot.
assert.match(el.innerHTML, /Send the folder as it is now to this link/);
assert.match(el.innerHTML, /data-pa="publish">Update/);
state.pubBySrc['doc.html'] = { mode: 'open', expiry: 1900000000, url: 'https://docs.test/doc-abc123/' };
state.items = [{ name: 'doc.html', mtime_epoch: 1800000000 }];
ctx.pop = { kind: 'share', name: 'doc.html', draft: null };
ctx.renderPop();
assert.doesNotMatch(el.innerHTML, /data-pa="publish">Update/);
state.items = [];
ctx.pop = { kind: 'share', name: 'slides/덱 #1', draft: null };
ctx.snapAt = () => 0;
state.pubBySrc[ctx.pop.name] = { mode: 'gated', expiry: 1900000000, url: 'https://docs.test/g/deck-abc123/' };
state.gatedEnabled = false;
ctx.renderPop();
assert.match(el.innerHTML, /data-pm="pw"[^>]*disabled/);
assert.doesNotMatch(html, /state.publicMode !== "local" \|\| !state.gatedEnabled/);
ctx.apiGet = async () => ({ ok: false, error: 'Share path not found' });
await ctx.openShareDeepLink('?share=missing');
assert.equal(errors.pop(), 'Share path not found');
await ctx.openShareDeepLink('?share=');
assert.equal(errors.pop(), 'Share path not found');
assert.match(html, /load\(\)\.then\(function \(\) \{ return openShareDeepLink\(window.location.search\); \}\)/);
console.log('deep-link JS: OK');
'''
        result = subprocess.run(['node', '--input-type=module', '-', str(APP / 'web/index.html')],
                                input=script, text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


    @unittest.skipUnless(shutil.which('node'), 'node required for web JavaScript regression')
    def test_published_root_folder_row_keeps_share_button(self):
        script = r'''
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const html = fs.readFileSync(process.argv[2], 'utf8');
const state = { docURL: '', pubBySrc: {}, confirming: {}, selected: {}, publicEnabled: true };
const ctx = { state, esc: String, hl: String, relTime: () => '', projectOf: () => '', pubChip: () => '', pubChips: () => '', iconFor: () => '',
  snapAt: () => 0, encodeURIComponent };
vm.createContext(ctx);
vm.runInContext(html.slice(html.indexOf('function rowHTML('), html.indexOf('function projectOf(')), ctx);
const dir = { name: 'deck', isDir: true, type: 'dir', mtime_epoch: 1 };
assert.doesNotMatch(ctx.rowHTML(dir), /data-act="share"/);
state.pubBySrc.deck = { mode: 'open', expiry: 1900000000, url: 'https://docs.test/deck-abc123/' };
assert.match(ctx.rowHTML(dir), /data-act="share" data-name="deck">Shared/);
console.log('folder row: OK');
'''
        result = subprocess.run(['node', '--input-type=module', '-', str(APP / 'web/index.html')],
                                input=script, text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
