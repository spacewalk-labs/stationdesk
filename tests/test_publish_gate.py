from http.server import ThreadingHTTPServer
import importlib.util
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).parents[1]
BACKEND = ROOT / 'apps/publish/server.py'
FUNNEL_CONF = ROOT / 'apps/publish/funnel.conf'
PUBLIC_SERVER_CONF = ROOT / 'apps/publish/examples/public-server.conf'
CUSTOM_DOMAIN_DOC = ROOT / 'apps/publish/docs/custom-domain.md'
WEB_INDEX = ROOT / 'apps/publish/web/index.html'
OWNER = 'owner@example.test'
NGINX_BIN = shutil.which('nginx') or ('/usr/sbin/nginx' if os.access('/usr/sbin/nginx', os.X_OK) else None)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http(url, method='GET', body=None, headers=None):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        resp = opener.open(req, timeout=10)
    except urllib.error.HTTPError as err:
        resp = err
    with resp:
        return resp.status, resp.read(), resp.headers


def _load_publish_module(env_overrides):
    saved = os.environ.copy()
    try:
        for key in list(os.environ):
            if key.startswith('STATIONDESK_'):
                del os.environ[key]
        os.environ.update(env_overrides)
        spec = importlib.util.spec_from_file_location(
            f'stationdesk_publish_gate_{time.time_ns()}', BACKEND)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        os.environ.clear()
        os.environ.update(saved)


class PublishGateUnitTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.share = self.base / 'share'
        self.share.mkdir()
        (self.share / 'doc.html').write_text(
            '<!doctype html><html><head><title>Secret Deck</title></head><body>top-secret-body</body></html>',
            encoding='utf-8',
        )
        self.env = {
            'STATIONDESK_OWNER': OWNER,
            'STATIONDESK_SHARE': str(self.share),
            'STATIONDESK_PUBLISH_PUBLIC_MODE': 'local',
            'STATIONDESK_PUBLISH_BASE_URL': 'https://docs.example.test',
            'STATIONDESK_PUBLISH_PUBLIC_DIR': str(self.base / 'state/publish/public'),
            'STATIONDESK_PUBLISH_GATED_DIR': str(self.base / 'state/publish/gated'),
            'STATIONDESK_PUBLISH_HTPASSWD_DIR': str(self.base / 'state/publish/htpasswd'),
            'STATIONDESK_PUBLISH_STATE_DIR': str(self.base / 'state/publish'),
            'STATIONDESK_PUBLISH_UPLOADS_DIR': str(self.base / 'uploads'),
        }
        self.app = _load_publish_module(self.env)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.app.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def test_owner_ui_and_gate_page_have_no_password_manager_triggers(self):
        web_html = WEB_INDEX.read_text(encoding='utf-8')
        for forbidden in ('type="password"', 'current-password', 'new-password'):
            self.assertNotIn(forbidden, web_html)
        self.assertIn('-webkit-text-security: disc', web_html)

        ok, res = self.app.publish_public('doc.html', 24, OWNER, 'gated', 'alpha-passcode')
        self.assertTrue(ok, res)
        slug = res['slug']
        code, raw, headers = _http(
            f'http://127.0.0.1:{self.port}/__gate/page',
            headers={'X-Gate-Slug': slug, 'X-Gate-Next': f'/g/{slug}/?v=1'},
        )
        html = raw.decode('utf-8')
        self.assertEqual(401, code)
        self.assertIsNone(headers.get('WWW-Authenticate'))
        self.assertEqual('no-store', headers.get('Cache-Control'))
        self.assertEqual('noindex, nofollow', headers.get('X-Robots-Tag'))
        self.assertEqual('no-referrer', headers.get('Referrer-Policy'))
        for forbidden in ('type="password"', 'name="password"', 'current-password', 'new-password'):
            self.assertNotIn(forbidden, html)
        for expected in ('name="code"', 'autocomplete="off"', '-webkit-text-security:disc',
                         'data-gate-form="1"', '한/영 키가 한글 상태입니다', f'value="/g/{slug}/?v=1"'):
            self.assertIn(expected, html)

    def test_long_passwords_reserved_member_and_safe_next_validation(self):
        self.assertFalse(self.app._files_valid({'index.html': b'ok', '__gate': b'nope'}))
        long_pw = '한글패스코드-' * 30  # > 72 bytes UTF-8, <= 1024 bytes
        self.assertGreater(len(long_pw.encode('utf-8')), 72)
        ok, res = self.app.publish_public('doc.html', 24, OWNER, 'gated', long_pw)
        self.assertTrue(ok, res)
        slug = res['slug']
        record = self.app._gate_record_read(slug)
        self.assertTrue(self.app._gate_verify_record(record, long_pw))

        too_long = 'x' * 1025
        ok_bad, err_bad = self.app.publish_public('doc.html', 24, OWNER, 'gated', too_long)
        self.assertFalse(ok_bad)
        self.assertIn('1024 bytes', err_bad)

        for unsafe in (
            '',
            'https://evil.example/steal',
            '//evil.example/steal',
            '/g/other-slug/',
            f'/g/{slug}/../other-slug/',
            f'/g/{slug}/%2e%2e/other-slug/',
            f'/g/{slug}/bad\\path',
            f'/g/{slug}/bad\r\nheader:1',
        ):
            self.assertEqual(f'/g/{slug}/', self.app._safe_gate_next(slug, unsafe))
        self.assertEqual(f'/g/{slug}/sub.html?a=1',
                         self.app._safe_gate_next(slug, f'/g/{slug}/sub.html?a=1#frag'))

    def test_cookie_lifecycle_secure_flag_semaphore_and_prefix_isolation(self):
        ok, res = self.app.publish_public('doc.html', 24, OWNER, 'gated', 'same-secret')
        self.assertTrue(ok, res)
        slug = res['slug']

        # HTTPS BASE_URL sets Secure on Set-Cookie; legacy password= field also accepted.
        body = urllib.parse.urlencode({'password': 'same-secret', 'next': f'/g/{slug}/'}).encode()
        code, _, headers = _http(
            f'http://127.0.0.1:{self.port}/__gate/login',
            method='POST',
            body=body,
            headers={'X-Gate-Slug': slug, 'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(303, code)
        set_cookie = headers.get('Set-Cookie', '')
        self.assertIn('HttpOnly', set_cookie)
        self.assertIn('SameSite=Lax', set_cookie)
        self.assertIn('Secure', set_cookie)
        self.assertIn(f'Path=/g/{slug}/', set_cookie)
        cookie_pair = set_cookie.split(';', 1)[0]

        # Valid cookie passes /__gate/check -> 204, wrong slug fails -> 401.
        c_ok, _, _ = _http(f'http://127.0.0.1:{self.port}/__gate/check',
                           headers={'X-Gate-Slug': slug, 'Cookie': cookie_pair})
        self.assertEqual(204, c_ok)
        c_wrong_slug, _, _ = _http(f'http://127.0.0.1:{self.port}/__gate/check',
                                   headers={'X-Gate-Slug': 'other-slug', 'Cookie': cookie_pair})
        self.assertEqual(401, c_wrong_slug)

        # Republishing with the SAME password generates a new salt and invalidates prior cookies.
        ok2, _ = self.app.publish_public('doc.html', 24, OWNER, 'gated', 'same-secret')
        self.assertTrue(ok2)
        c_stale, _, _ = _http(f'http://127.0.0.1:{self.port}/__gate/check',
                              headers={'X-Gate-Slug': slug, 'Cookie': cookie_pair})
        self.assertEqual(401, c_stale)

        # Bounded scrypt concurrency: holding both semaphore slots yields immediate 503.
        self.assertTrue(self.app._GATE_LOGIN_SEMAPHORE.acquire(blocking=False))
        self.assertTrue(self.app._GATE_LOGIN_SEMAPHORE.acquire(blocking=False))
        try:
            c_busy, busy_raw, busy_headers = _http(
                f'http://127.0.0.1:{self.port}/__gate/login',
                method='POST',
                body=body,
                headers={'X-Gate-Slug': slug, 'Content-Type': 'application/x-www-form-urlencoded'},
            )
            self.assertEqual(503, c_busy)
            self.assertEqual('1', busy_headers.get('Retry-After'))
            self.assertIn(b'Too many attempts', busy_raw)
        finally:
            self.app._GATE_LOGIN_SEMAPHORE.release()
            self.app._GATE_LOGIN_SEMAPHORE.release()

        # Oversized body returns 413.
        c_big, _, _ = _http(
            f'http://127.0.0.1:{self.port}/__gate/login',
            method='POST',
            body=b'code=' + (b'a' * 5000),
            headers={'X-Gate-Slug': slug, 'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(413, c_big)

        # /publish/__gate/login cannot bypass the top-level /__gate/* boundary.
        c_prefixed, _, _ = _http(
            f'http://127.0.0.1:{self.port}/publish/__gate/login',
            method='POST',
            body=body,
            headers={'X-Gate-Slug': slug, 'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(403, c_prefixed)

    def test_legacy_htpasswd_gated_document_survives_upgrade_sweep_login_and_rollback(self):
        import json
        from unittest.mock import patch

        slug = 'legacy-deck-a1b2c3'
        # Pre-computed valid bcrypt $2y$05$ hash for "legacy-pass-123".
        legacy_hash = '$2y$05$b6WAwkWQY34wg4Fhv1/pMOYnxxnuxqItFa/vMr3HPDJJIE2HxbFMm'
        gated_dir = Path(self.app.GATED_DIR) / slug
        gated_dir.mkdir(parents=True, exist_ok=True)
        (gated_dir / 'index.html').write_text('<p>legacy-body</p>', encoding='utf-8')
        auth_dir = Path(self.app.HTPASSWD_DIR)
        auth_dir.mkdir(parents=True, exist_ok=True)
        legacy_file = auth_dir / f'{slug}.htpasswd'
        legacy_file.write_text(f'{slug}:{legacy_hash}\n', encoding='utf-8')
        now = int(time.time())
        state_file = Path(self.app.STATE_FILE)
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({
            'version': 1,
            'items': {
                slug: {
                    'owner': OWNER,
                    'src': 'doc.html',
                    'title': 'Legacy Deck',
                    'expiry': now + 86400,
                    'created': now - 60,
                    'bytes': 18,
                    'mode': 'gated',
                    'indexed': False,
                    'snapshot_at': now - 60,
                },
            },
        }), encoding='utf-8')

        # Startup sweep and owner listing must keep the live .htpasswd credential intact.
        self.assertEqual([], self.app._local_sweep_only())
        listed = self.app.public_list(OWNER)['items']
        self.assertEqual([slug], [it['slug'] for it in listed])
        self.assertTrue(legacy_file.is_file())

        # Gate page renders 401 HTML (not 404), and login succeeds with the original password.
        c_page, page_raw, _ = _http(f'http://127.0.0.1:{self.port}/__gate/page',
                                    headers={'X-Gate-Slug': slug})
        self.assertEqual(401, c_page)
        self.assertIn(b'Legacy Deck', page_raw)

        c_wrong, _, _ = _http(
            f'http://127.0.0.1:{self.port}/__gate/login',
            method='POST',
            body=urllib.parse.urlencode({'code': 'wrong-pw'}).encode(),
            headers={'X-Gate-Slug': slug, 'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(401, c_wrong)

        c_ok, _, hdrs = _http(
            f'http://127.0.0.1:{self.port}/__gate/login',
            method='POST',
            body=urllib.parse.urlencode({'code': 'legacy-pass-123'}).encode(),
            headers={'X-Gate-Slug': slug, 'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(303, c_ok)
        legacy_cookie = hdrs.get('Set-Cookie', '').split(';', 1)[0]
        c_chk, _, _ = _http(f'http://127.0.0.1:{self.port}/__gate/check',
                            headers={'X-Gate-Slug': slug, 'Cookie': legacy_cookie})
        self.assertEqual(204, c_chk)
        self.assertTrue(legacy_file.is_file(), 'live .htpasswd kept for rollback safety until republished')

        # Also exercise the libcrypt fallback when python3-bcrypt is absent.
        with patch.dict('sys.modules', {'bcrypt': None}):
            self.assertTrue(self.app._verify_legacy_bcrypt(slug, legacy_hash, 'legacy-pass-123'))
            self.assertFalse(self.app._verify_legacy_bcrypt(slug, legacy_hash, 'wrong-pw'))

        # Mid-commit failure during republish rolls back the legacy .htpasswd credential.
        with patch.object(self.app, '_gate_hash', side_effect=OSError('disk full')):
            ok_fail, _ = self.app.publish_public('doc.html', 24, OWNER, 'gated', 'rotated-pw')
        self.assertFalse(ok_fail)
        self.assertTrue(legacy_file.is_file())
        self.assertFalse((auth_dir / f'{slug}.gate').exists())

        # Successful republish migrates to .gate, removes .htpasswd, and invalidates legacy cookie.
        ok_rot, _ = self.app.publish_public('doc.html', 24, OWNER, 'gated', 'rotated-pw')
        self.assertTrue(ok_rot)
        self.assertFalse(legacy_file.exists())
        self.assertTrue((auth_dir / f'{slug}.gate').is_file())
        c_stale, _, _ = _http(f'http://127.0.0.1:{self.port}/__gate/check',
                              headers={'X-Gate-Slug': slug, 'Cookie': legacy_cookie})
        self.assertEqual(401, c_stale)


@unittest.skipUnless(NGINX_BIN, 'nginx binary required')
class PublishGateNginxIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.share = self.base / 'share'
        self.share.mkdir()
        (self.share / 'entry.html').write_text(
            '<!doctype html><html><head><title>Entry Deck</title></head>'
            '<body><a href="child.html">Child</a> entry-secret-marker</body></html>',
            encoding='utf-8',
        )
        (self.share / 'child.html').write_text(
            '<!doctype html><html><head><title>Child Deck</title></head><body>child-secret-marker</body></html>',
            encoding='utf-8',
        )
        (self.share / 'victim.html').write_text(
            '<!doctype html><html><head><title>Victim Deck</title></head><body>victim-secret-marker</body></html>',
            encoding='utf-8',
        )

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            self.nginx_port = s.getsockname()[1]

        self.state_root = self.base / 'state'
        for sub, mode in (('publish/public', 0o755), ('publish/gated', 0o755), ('publish/htpasswd', 0o700)):
            target = self.state_root / sub
            target.mkdir(parents=True, exist_ok=True)
            target.chmod(mode)

        self.env = {
            'STATIONDESK_OWNER': OWNER,
            'STATIONDESK_SHARE': str(self.share),
            'STATIONDESK_PUBLISH_PUBLIC_MODE': 'local',
            'STATIONDESK_PUBLISH_BASE_URL': f'http://127.0.0.1:{self.nginx_port}',
            'STATIONDESK_PUBLISH_PUBLIC_DIR': str(self.state_root / 'publish/public'),
            'STATIONDESK_PUBLISH_GATED_DIR': str(self.state_root / 'publish/gated'),
            'STATIONDESK_PUBLISH_HTPASSWD_DIR': str(self.state_root / 'publish/htpasswd'),
            'STATIONDESK_PUBLISH_STATE_DIR': str(self.state_root / 'publish'),
            'STATIONDESK_PUBLISH_UPLOADS_DIR': str(self.base / 'uploads'),
        }
        self.app = _load_publish_module(self.env)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.app.Handler)
        self.backend_port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        rendered_funnel = (
            FUNNEL_CONF.read_text(encoding='utf-8')
            .replace('${STATIONDESK_STATE}', str(self.state_root))
            .replace('${STATIONDESK_PORT}', str(self.backend_port))
        )
        fragment_path = self.base / 'funnel-rendered.conf'
        fragment_path.write_text(rendered_funnel, encoding='utf-8')

        for tmp_name in ('body', 'proxy', 'fcgi', 'uwsgi', 'scgi'):
            (self.base / f'tmp-{tmp_name}').mkdir()

        nginx_conf = self.base / 'nginx.conf'
        nginx_conf.write_text(
            f'worker_processes 1;\n'
            f'pid {self.base}/nginx.pid;\n'
            f'error_log {self.base}/error.log;\n'
            f'events {{ worker_connections 64; }}\n'
            f'http {{\n'
            f'    default_type application/octet-stream;\n'
            f'    access_log off;\n'
            f'    client_body_temp_path {self.base}/tmp-body;\n'
            f'    proxy_temp_path {self.base}/tmp-proxy;\n'
            f'    fastcgi_temp_path {self.base}/tmp-fcgi;\n'
            f'    uwsgi_temp_path {self.base}/tmp-uwsgi;\n'
            f'    scgi_temp_path {self.base}/tmp-scgi;\n'
            f'    server {{\n'
            f'        listen 127.0.0.1:{self.nginx_port};\n'
            f'        include {fragment_path};\n'
            f'    }}\n'
            f'}}\n',
            encoding='utf-8',
        )
        boot_log = str(self.base / 'boot.log')
        subprocess.run([NGINX_BIN, '-e', boot_log, '-t', '-c', str(nginx_conf)],
                       check=True, capture_output=True, text=True)
        self.nginx = subprocess.Popen([NGINX_BIN, '-e', boot_log, '-c', str(nginx_conf), '-g', 'daemon off;'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                with socket.create_connection(('127.0.0.1', self.nginx_port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)

    def tearDown(self):
        if getattr(self, 'nginx', None) and self.nginx.poll() is None:
            self.nginx.terminate()
            try:
                self.nginx.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.nginx.kill()
        if getattr(self, 'nginx', None) and self.nginx.stderr:
            self.nginx.stderr.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def test_end_to_end_nginx_auth_request_and_slug_isolation(self):
        ok_plan, plan = self.app.plan_bundle('entry.html', owner=OWNER)
        self.assertTrue(ok_plan, plan)
        docs = [d['name'] for d in plan['docs']]
        ok_a, res_a = self.app.publish_public(
            'entry.html', 24, OWNER, 'gated', 'pass-alpha', docs=docs, plan_id=plan['plan_id'])
        self.assertTrue(ok_a, res_a)
        slug_a = res_a['slug']

        ok_b, res_b = self.app.publish_public('victim.html', 24, 'other@example.test', 'gated', 'pass-victim')
        self.assertTrue(ok_b, res_b)
        slug_b = res_b['slug']

        base = f'http://127.0.0.1:{self.nginx_port}'

        # 1. Missing trailing slash redirects to /g/<slug>/ so Path=/g/<slug>/ cookie matches.
        code, _, hdrs = _http(f'{base}/g/{slug_a}')
        self.assertEqual(301, code)
        self.assertEqual(f'/g/{slug_a}/', hdrs.get('Location'))

        # 2. Internal subrequest endpoint is unreachable externally.
        code, _, _ = _http(f'{base}/__gate_check')
        self.assertEqual(404, code)

        # 3. Unauthenticated GET & HEAD serve 401 HTML gate without Basic Auth challenge.
        code, html_bytes, hdrs = _http(f'{base}/g/{slug_a}/child.html?tab=2')
        self.assertEqual(401, code)
        self.assertIsNone(hdrs.get('WWW-Authenticate'))
        self.assertIn(f'value="/g/{slug_a}/child.html?tab=2"'.encode(), html_bytes)
        self.assertNotIn(b'child-secret-marker', html_bytes)

        head_code, head_body, head_hdrs = _http(f'{base}/g/{slug_a}/', method='HEAD')
        self.assertEqual(401, head_code)
        self.assertEqual(b'', head_body)
        self.assertIsNone(head_hdrs.get('WWW-Authenticate'))

        # 4. GET on /g/<slug>/__gate redirects cleanly to /g/<slug>/.
        code, _, hdrs = _http(f'{base}/g/{slug_a}/__gate')
        self.assertEqual(303, code)
        self.assertEqual(f'/g/{slug_a}/', hdrs.get('Location'))

        # 5. Wrong passcode returns 401 HTML; right passcode returns 303 + Set-Cookie (no Secure on HTTP).
        wrong_form = urllib.parse.urlencode({'code': 'wrong', 'next': f'/g/{slug_a}/child.html?tab=2'}).encode()
        code, wrong_html, _ = _http(
            f'{base}/g/{slug_a}/__gate',
            method='POST',
            body=wrong_form,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(401, code)
        self.assertIn(b'Incorrect access code', wrong_html)

        right_form = urllib.parse.urlencode({'code': 'pass-alpha', 'next': f'/g/{slug_a}/child.html?tab=2'}).encode()
        code, _, hdrs = _http(
            f'{base}/g/{slug_a}/__gate',
            method='POST',
            body=right_form,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(303, code)
        self.assertEqual(f'/g/{slug_a}/child.html?tab=2', hdrs.get('Location'))
        set_cookie = hdrs.get('Set-Cookie', '')
        self.assertNotIn('Secure', set_cookie)
        cookie_a = set_cookie.split(';', 1)[0]

        # 6. Authenticated GET & Range requests serve static snapshot files via nginx alias.
        code, child_body, _ = _http(f'{base}/g/{slug_a}/child.html?tab=2', headers={'Cookie': cookie_a})
        self.assertEqual(200, code)
        self.assertIn(b'child-secret-marker', child_body)

        code, part_body, _ = _http(f'{base}/g/{slug_a}/', headers={'Cookie': cookie_a, 'Range': 'bytes=0-14'})
        self.assertEqual(206, code)
        self.assertEqual(15, len(part_body))

        # 7. Raw path traversal /g/<slug_a>/../<slug_b>/ with slug_a's cookie MUST NOT unlock slug_b.
        with socket.create_connection(('127.0.0.1', self.nginx_port), timeout=5) as sock:
            raw_req = (
                f'GET /g/{slug_a}/../{slug_b}/ HTTP/1.1\r\n'
                f'Host: 127.0.0.1:{self.nginx_port}\r\n'
                f'Cookie: {cookie_a}\r\n'
                f'Connection: close\r\n\r\n'
            ).encode('ascii')
            sock.sendall(raw_req)
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        raw_resp = b''.join(chunks)
        status_line = raw_resp.split(b'\r\n', 1)[0]
        self.assertIn(b'401', status_line)
        self.assertNotIn(b'victim-secret-marker', raw_resp)

        # 8. Revoking slug_a immediately returns 404 even when presenting cookie_a.
        self.assertTrue(self.app.public_revoke(slug_a, OWNER)['ok'])
        code, _, _ = _http(f'{base}/g/{slug_a}/', headers={'Cookie': cookie_a})
        self.assertEqual(404, code)
        code, _, _ = _http(f'{base}/g/{slug_a}/__gate', method='POST', body=right_form,
                           headers={'Content-Type': 'application/x-www-form-urlencoded'})
        self.assertEqual(404, code)

    def test_public_server_example_and_custom_domain_nginx_syntax(self):
        boot_log = str(self.base / 'syntax-boot.log')
        # 1. Verify apps/publish/examples/public-server.conf inside an http{} block.
        example_conf = self.base / 'example-wrapper.conf'
        example_server = PUBLIC_SERVER_CONF.read_text(encoding='utf-8').replace(
            'listen 127.0.0.1:19928;', 'listen 127.0.0.1:29928;')
        example_conf.write_text(
            f'worker_processes 1;\n'
            f'pid {self.base}/ex.pid;\n'
            f'error_log {self.base}/ex-error.log;\n'
            f'events {{ worker_connections 32; }}\n'
            f'http {{\n'
            f'    access_log off;\n'
            f'    client_body_temp_path {self.base}/tmp-body;\n'
            f'    proxy_temp_path {self.base}/tmp-proxy;\n'
            f'    fastcgi_temp_path {self.base}/tmp-fcgi;\n'
            f'    uwsgi_temp_path {self.base}/tmp-uwsgi;\n'
            f'    scgi_temp_path {self.base}/tmp-scgi;\n'
            f'{example_server}\n'
            f'}}\n',
            encoding='utf-8',
        )
        subprocess.run([NGINX_BIN, '-e', boot_log, '-t', '-c', str(example_conf)],
                       check=True, capture_output=True, text=True)

        # 2. Extract and verify the standalone nginx config fenced block in docs/custom-domain.md.
        import re
        match = re.search(r'```nginx\n(.*?)\n```', CUSTOM_DOMAIN_DOC.read_text(encoding='utf-8'), re.S)
        self.assertIsNotNone(match, 'nginx block missing in custom-domain.md')
        doc_conf_text = (
            match.group(1)
            .replace('/opt/stationdesk/state/publish-origin', str(self.base / 'doc-origin'))
            .replace('listen 127.0.0.1:19928;', 'listen 127.0.0.1:29929;')
        )
        for sub in ('', 'tmp-body', 'tmp-proxy', 'tmp-fcgi', 'tmp-uwsgi', 'tmp-scgi'):
            (self.base / 'doc-origin' / sub).mkdir(parents=True, exist_ok=True)
        doc_conf = self.base / 'doc-origin/nginx.conf'
        doc_conf.write_text(doc_conf_text, encoding='utf-8')
        subprocess.run([NGINX_BIN, '-e', boot_log, '-t', '-c', str(doc_conf)],
                       check=True, capture_output=True, text=True)


if __name__ == '__main__':
    unittest.main()
