"""Public snapshots read the same built-in document assets nginx serves."""
import importlib.util
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch


APP = Path(__file__).parents[1] / 'apps/publish'
spec = importlib.util.spec_from_file_location('publish_assets', APP / 'server.py')
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)


class SnapshotAssetTests(unittest.TestCase):
    def test_default_template_inlines_builtin_assets_before_share_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / '_assets').mkdir()
            (share / '_assets/doc.css').write_text('SHADOW_CSS')
            (share / '_assets/doc.js').write_text('SHADOW_JS')
            (share / 'base.html').write_text((APP / 'share-docs/templates/base.html').read_text())
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('base.html')
            html = snapshot.decode()
            self.assertEqual([], warnings)
            self.assertIn((APP / 'share-docs/assets/doc.css').read_text().replace('</style', '<\\/style'), html)
            self.assertIn((APP / 'share-docs/assets/doc.js').read_text().replace('</script', '<\\/script'), html)
            self.assertNotIn('SHADOW_CSS', html)
            self.assertNotIn('SHADOW_JS', html)
            self.assertNotRegex(html, r'(?:href|src)="/_assets/')

    def test_nested_builtin_paths_and_relative_references_stay_inside_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            assets = root / 'app/share-docs/assets'
            (assets / 'nested').mkdir(parents=True)
            (assets / 'nested/theme.css').write_text('body { color: red }')
            (assets / 'image.svg').write_text('<svg/>')
            share = root / 'share'
            share.mkdir()
            with patch.object(publish, '__file__', str(root / 'app/server.py')), patch.object(publish, 'ROOT', str(share)):
                data, err = publish._read_share_file('/_assets/nested/theme.css?v=1#theme', str(share))
                self.assertEqual((b'body { color: red }', None), (data, err))
                data, err = publish._read_share_file('../image.svg', str(assets / 'nested'))
                self.assertEqual((b'<svg/>', None), (data, err))
                for ref in ('/_assets/../../../outside', '../../outside'):
                    data, err = publish._read_share_file(ref, str(assets / 'nested'))
                    self.assertIsNone(data)
                    self.assertEqual('outside share dir', err)

    def test_share_own_assets_answer_when_builtin_has_no_such_file(self):
        # Documents made before StationDesk link /_assets/legacy-doc.css kept in the share itself.
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / '_assets').mkdir()
            (share / '_assets/legacy-doc.css').write_text('OLD_DOC_CSS')
            (share / '_assets/doc.css').write_text('SHADOW_CSS')
            with patch.object(publish, 'ROOT', str(share)):
                self.assertEqual((b'OLD_DOC_CSS', None), publish._read_share_file('/_assets/legacy-doc.css', str(share)))
                builtin = (APP / 'share-docs/assets/doc.css').read_bytes()
                self.assertEqual((builtin, None), publish._read_share_file('/_assets/doc.css', str(share)))
                self.assertEqual('outside share dir', publish._read_share_file('/_assets/../../outside', str(share))[1])

    def test_shipped_template_css_has_no_unhandled_import_or_url_dependencies(self):
        # The current template assets are self-contained. If they gain nested
        # imports/images, the snapshot builder must inline those before release.
        for stylesheet in (APP / 'share-docs/assets').glob('*.css'):
            css = re.sub(r'/\*.*?\*/', '', stylesheet.read_text(), flags=re.S)
            self.assertNotRegex(css, r'(?i)@import\b|url\s*\(', stylesheet.name)

    def test_standalone_style_and_inline_script_bodies_are_not_rewritten(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / '_assets').mkdir()
            (share / '_assets/extra.css').write_text('.extra { color: green; }')
            (share / '_assets/extra.js').write_text('window.__extra = 1;')
            (share / 'secret.png').write_bytes(b'\x89PNG_SECRET')
            (share / 'real.png').write_bytes(b'\x89PNG_REAL')
            (share / 'standalone.html').write_text(
                '<!doctype html><html><head><title>Standalone</title>\n'
                '<style>\n'
                '/* 사용:\n'
                '   <link rel="stylesheet" href="/_assets/extra.css">\n'
                '   <script type="module" src="/_assets/extra.js"></script>\n'
                '   <img src="secret.png">\n'
                '*/\n'
                '* { box-sizing: border-box; }\n'
                '</style>\n'
                '<link rel="stylesheet" href="/_assets/extra.css">\n'
                '</head><body>\n'
                '<img src="real.png" alt="ok">\n'
                '<script>\n'
                'const example = \'<link rel="stylesheet" href="/_assets/extra.css"><img src="secret.png">\';\n'
                '</script>\n'
                '<script type="module" src="/_assets/extra.js"></script>\n'
                '</body></html>\n'
            )
            files = {}
            with patch.object(publish, 'ROOT', str(share)):
                title, snapshot, warnings = publish.bundle_single_file('standalone.html', files=files)
            html = snapshot.decode()
            self.assertEqual('Standalone', title)
            self.assertEqual([], warnings)
            # Standalone <style> keeps its comment intact and is not prematurely closed.
            self.assertIn(
                '/* 사용:\n'
                '   <link rel="stylesheet" href="/_assets/extra.css">\n'
                '   <script type="module" src="/_assets/extra.js"></script>\n'
                '   <img src="secret.png">\n'
                '*/\n'
                '* { box-sizing: border-box; }\n'
                '</style>',
                html,
            )
            # Inline <script> string literal is untouched, while real external assets are bundled.
            self.assertIn(
                'const example = \'<link rel="stylesheet" href="/_assets/extra.css"><img src="secret.png">\';',
                html,
            )
            self.assertEqual(2, html.lower().count('</style>'))
            self.assertIn('<style>\n.extra { color: green; }\n</style>', html)
            self.assertIn('<script type="module">\nwindow.__extra = 1;\n</script>', html)
            self.assertEqual({'real.png'}, set(files))

    def test_attr_examples_textarea_and_slashed_style_end_do_not_hide_real_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / '_assets').mkdir()
            (share / '_assets/extra.css').write_text('.ok { color: blue; }')
            (share / '_assets/extra.js').write_text('window.__ok = 1;')
            (share / 'doc.html').write_text(
                '<!doctype html><html><head><title>Edge</title>'
                '<style>.a{}</style/>'
                '<div data-example="<script>"></div>'
                '<textarea><style></textarea>'
                '<link rel="stylesheet" href="/_assets/extra.css">'
                '</head><body>'
                '<script type="module" src="/_assets/extra.js"> </script >'
                '</body></html>'
            )
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('doc.html')
            html = snapshot.decode()
            self.assertEqual([], warnings)
            self.assertIn('<style>\n.ok { color: blue; }\n</style>', html)
            self.assertIn('<script type="module">\nwindow.__ok = 1;\n</script>', html)
            self.assertIn('<div data-example="<script>"></div>', html)
            self.assertIn('<textarea><style></textarea>', html)

    def test_img_alt_src_like_text_and_script_data_module_are_not_misread(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / '_assets').mkdir()
            (share / '_assets/plain.js').write_text('window.__plain = 1;')
            (share / 'draft.png').write_bytes(b'\x89PNG_DRAFT_SECRET')
            (share / 'final.png').write_bytes(b'\x89PNG_FINAL')
            (share / 'doc.html').write_text(
                '<!doctype html><html><head><title>Alt</title></head><body>'
                '<img alt=\'<!-- src="draft.png" -->\' src="final.png">'
                '<script data-loader="module" src="/_assets/plain.js"></script>'
                '</body></html>'
            )
            files = {}
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('doc.html', files=files)
                _, legacy, legacy_warnings = publish.bundle_single_file('doc.html')
            html = snapshot.decode()
            legacy_html = legacy.decode()
            self.assertEqual([], warnings)
            self.assertEqual([], legacy_warnings)
            self.assertEqual({'final.png'}, set(files))
            self.assertIn('alt=\'<!-- src="draft.png" -->\'', html)
            self.assertIn('src="final.png"', html)
            import base64
            self.assertNotIn(base64.b64encode(b'\x89PNG_DRAFT_SECRET').decode('ascii'), legacy_html)
            self.assertIn(base64.b64encode(b'\x89PNG_FINAL').decode('ascii'), legacy_html)
            self.assertIn('<script>\nwindow.__plain = 1;\n</script>', html)
            self.assertNotIn('<script type="module">', html)

    def test_entity_refs_decode_once_and_unquoted_html_boundaries_are_respected(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / 'style&copy.css').write_text('.real-amp { color: green; }')
            (share / 'style\u00a9.css').write_text('.wrong-decoded { color: red; }')
            (share / 'app&copy.js').write_text('window.__amp = 1;')
            (share / 'app\u00a9.js').write_text('window.__wrong = 1;')
            (share / 'alt.css').write_text('.alt-only { color: orange; }')
            (share / 'draft.png').write_bytes(b'\x89PNG_DRAFT')
            (share / 'preview.png').write_bytes(b'\x89PNG_PREVIEW')
            (share / 'dup.png').write_bytes(b'\x89PNG_DUP')
            (share / 'doc.html').write_text(
                '<!doctype html><html><head><title>Entities</title>'
                '<link rel="stylesheet" href="style&amp;copy.css">'
                '<link rel="alternate stylesheet" href="alt.css">'
                '</head><body>'
                '<img data-label=preview\u00a0src=draft.png>'
                '<img src=preview.png/>'
                '<img src src="dup.png">'
                '<script src="app&amp;copy.js"></script>'
                '</body></html>'
            )
            files = {}
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('doc.html', files=files)
                _, legacy, _ = publish.bundle_single_file('doc.html')
            html = snapshot.decode()
            legacy_html = legacy.decode()
            self.assertIn('.real-amp { color: green; }', html)
            self.assertNotIn('.wrong-decoded', html)
            self.assertIn('window.__amp = 1;', html)
            self.assertNotIn('window.__wrong', html)
            self.assertNotIn('.alt-only', html)
            self.assertEqual(set(), set(files))
            self.assertNotIn('data:image/', legacy_html)
            self.assertEqual(1, len(warnings))
            self.assertIn('preview.png/', warnings[0])

    def test_html5_tokenizer_boundaries_leading_eq_script_iframe_rel_and_unicode(self):
        import base64
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / 'style&copycat.css').write_text('.copycat-ok { color: teal; }')
            (share / 'style\u00a9cat.css').write_text('.copycat-wrong { color: red; }')
            (share / 'tab.css').write_text('.tab-rel-ok { color: navy; }')
            (share / 'nbsp.css').write_text('.nbsp-rel-wrong { color: red; }')
            (share / 'draft.css').write_text('.eq-href-wrong { color: red; }')
            (share / 'draft.js').write_text('window.__eqSrcWrong = 1;')
            (share / 'draft.png').write_bytes(b'\x89PNG_DRAFT_BAD')
            (share / 'dup.png').write_bytes(b'\x89PNG_DUP_BAD')
            (share / 'final.png').write_bytes(b'\x89PNG_FINAL_GOOD')
            (share / 'doc.html').write_text(
                '<!doctype html>\r\n<html><head><title>🚀 Spec</title>\r\n'
                '<link rel="stylesheet" href="style&copycat.css">\r\n'
                '<link rel="stylesheet" =href="draft.css">\r\n'
                '<link rel="preview\u00a0stylesheet" href="nbsp.css">\r\n'
                '<link rel="preview\tstylesheet" href="tab.css">\r\n'
                '</head><body>\r\n'
                '<p>🎉 emoji + CRLF</p>\r\n'
                '<script =src="draft.js"></script>\r\n'
                '<script><!--<script></script><img src=draft.png>--></script>\r\n'
                '<iframe><img src=draft.png></iframe>\r\n'
                '<img src="final.png" src="dup.png">\r\n'
                '</body></html>\r\n'
            )
            files = {}
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('doc.html', files=files)
                _, legacy, legacy_warnings = publish.bundle_single_file('doc.html')
            html = snapshot.decode()
            legacy_html = legacy.decode()
            self.assertEqual([], warnings)
            self.assertEqual([], legacy_warnings)
            self.assertIn('.copycat-ok { color: teal; }', html)
            self.assertNotIn('.copycat-wrong', html)
            self.assertIn('.tab-rel-ok { color: navy; }', html)
            self.assertNotIn('.nbsp-rel-wrong', html)
            self.assertNotIn('.eq-href-wrong', html)
            self.assertIn('<link rel="stylesheet" =href="draft.css">', html)
            self.assertNotIn('__eqSrcWrong', html)
            self.assertIn('<script =src="draft.js"></script>', html)
            self.assertIn('<script><!--<script></script><img src=draft.png>--></script>', html)
            self.assertIn('<iframe><img src=draft.png></iframe>', html)
            self.assertEqual({'final.png'}, set(files))
            self.assertIn('<img src="final.png" src="dup.png">', html)
            self.assertNotIn(base64.b64encode(b'\x89PNG_DRAFT_BAD').decode('ascii'), legacy_html)
            self.assertNotIn(base64.b64encode(b'\x89PNG_DUP_BAD').decode('ascii'), legacy_html)
            self.assertIn(base64.b64encode(b'\x89PNG_FINAL_GOOD').decode('ascii'), legacy_html)

            # Unclosed repeated start tags stay linear and read no assets.
            (share / 'unclosed.html').write_text('<style ' * 8000)
            with patch.object(publish, 'ROOT', str(share)):
                _, unclosed_out, unclosed_warnings = publish.bundle_single_file('unclosed.html', files={})
            self.assertEqual([], unclosed_warnings)
            self.assertEqual(b'<style ' * 8000, unclosed_out)

    def test_svg_cdata_ascii_script_end_bang_comment_and_long_entity(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / 'real.css').write_text('.after-bang { color: purple; }')
            (share / 'secret.png').write_bytes(b'\x89PNG_SECRET_CDATA')
            (share / 'doc.html').write_text(
                '<!doctype html><html><head><title>CDATA</title>'
                '<!-- comment ending with bang --!>'
                '<link rel="stylesheet" href="real.css">'
                '</head><body>'
                '<svg><![CDATA[ <a href="#">x</a> <img src="secret.png"> ]]></svg>'
                '<script>const s = "</\u017fcript><img src=secret.png>";</script>'
                f'<div data-x="&{"a" * 5000}"></div>'
                '</body></html>'
            )
            files = {}
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('doc.html', files=files)
            html = snapshot.decode()
            self.assertEqual([], warnings)
            self.assertIn('.after-bang { color: purple; }', html)
            self.assertEqual(set(), set(files))
            self.assertIn('<![CDATA[ <a href="#">x</a> <img src="secret.png"> ]]>', html)
            self.assertIn('const s = "</\u017fcript><img src=secret.png>";', html)

    def test_integrity_protected_assets_are_not_inlined(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / 'sri.css').write_text('.sri-secret { color: red; }')
            (share / 'sri.js').write_text('window.__sriSecret = 1;')
            (share / 'plain.css').write_text('.plain-ok { color: green; }')
            (share / 'plain.js').write_text('window.__plainOk = 1;')
            sri_hash = 'sha384-oqVuAfXRKap7fdgcCY5uykM6+R9GqQ8K/uxy9rx7HNQlGYl1kPzQho1wx4JwY8wC'
            sri_link = f'<link rel="stylesheet" href=sri.css integrity="{sri_hash}">'
            sri_script = f'<script src=sri.js integrity="{sri_hash}"></script>'
            (share / 'doc.html').write_text(
                '<!doctype html><html><head><title>SRI</title>'
                f'{sri_link}'
                '<link rel="stylesheet" href="plain.css">'
                '</head><body>'
                f'{sri_script}'
                '<script src="plain.js"></script>'
                '</body></html>'
            )
            with patch.object(publish, 'ROOT', str(share)):
                _, snap_default, warn_default = publish.bundle_single_file('doc.html')
                _, snap_files, warn_files = publish.bundle_single_file('doc.html', files={})
            for snap, warn in ((snap_default, warn_default), (snap_files, warn_files)):
                html = snap.decode()
                self.assertEqual([], warn)
                self.assertIn(sri_link, html)
                self.assertIn(sri_script, html)
                self.assertNotIn('.sri-secret', html)
                self.assertNotIn('__sriSecret', html)
                self.assertIn('.plain-ok { color: green; }', html)
                self.assertIn('window.__plainOk = 1;', html)

    def test_non_js_script_types_and_html_bogus_cdata_are_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            (share / 'stats.js').write_text('window.__consentBlocked = 1;')
            (share / 'exec.js').write_text('window.__execOk = 1;')
            (share / 'after.css').write_text('.after-html-cdata { color: green; }')
            blocked_script = '<script type=text/plain data-cookieconsent=statistics src=stats.js></script>'
            (share / 'doc.html').write_text(
                '<!doctype html><html><head><title>Consent</title>'
                '<![CDATA[ bogus html comment >'
                '<link rel="stylesheet" href="after.css">'
                '</head><body>'
                f'{blocked_script}'
                '<script type="text/javascript" src="exec.js"></script>'
                '</body></html>'
            )
            with patch.object(publish, 'ROOT', str(share)):
                _, snapshot, warnings = publish.bundle_single_file('doc.html', files={})
            html = snapshot.decode()
            self.assertEqual([], warnings)
            self.assertIn(blocked_script, html)
            self.assertNotIn('__consentBlocked', html)
            self.assertIn('window.__execOk = 1;', html)
            self.assertIn('.after-html-cdata { color: green; }', html)


class SnapshotImageFileTests(unittest.TestCase):
    OWNER = 'owner@example.test'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.share = self.root / 'share'
        self.share.mkdir()
        self.env = {
            'STATIONDESK_SHARE': str(self.share),
            'STATIONDESK_OWNER': self.OWNER,
            'STATIONDESK_FQDN': '',
            'STATIONDESK_ROOT': str(self.root),
            'STATIONDESK_PUBLISH_PUBLIC_MODE': 'local',
            'STATIONDESK_PUBLISH_BASE_URL': 'https://docs.example.test',
            'STATIONDESK_PUBLISH_PUBLIC_DIR': str(self.root / 'public'),
            'STATIONDESK_PUBLISH_GATED_DIR': str(self.root / 'gated'),
            'STATIONDESK_PUBLISH_HTPASSWD_DIR': str(self.root / 'auth'),
            'STATIONDESK_PUBLISH_STATE_DIR': str(self.root / 'state'),
        }

    def load(self, **extra):
        context = patch.dict('os.environ', self.env | extra)
        context.start()
        self.addCleanup(context.stop)
        spec = importlib.util.spec_from_file_location('publish_img_files', APP / 'server.py')
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        return app

    def test_local_snapshot_ships_images_as_flat_files_not_base64_html(self):
        app = self.load()
        (self.share / 'photo #1.jpg').write_bytes(b'\xff\xd8\xffPHOTO')
        (self.share / 'subA').mkdir()
        (self.share / 'subB').mkdir()
        (self.share / 'subA/chart.png').write_bytes(b'\x89PNG_A')
        (self.share / 'subB/chart.png').write_bytes(b'\x89PNG_B')
        (self.share / 'secret.png').write_bytes(b'NOPE')
        (self.share / 'doc.html').write_text(
            '<!doctype html><html><head><title>Fast Doc</title>'
            '<link rel="stylesheet" href="/_assets/doc.css"></head><body>'
            '<img src="photo%20%231.jpg" alt="p">'
            '<a href="subA/chart.png"><img src="subA/chart.png" alt="a"></a>'
            '<img src="subB/chart.png" alt="b">'
            '<!-- <img src="secret.png"> -->'
            '<script type="module" src="/_assets/doc.js"></script></body></html>'
        )
        ok, result = app.publish_public('doc.html', 24, self.OWNER)
        self.assertTrue(ok, result)
        self.assertEqual([], result['warnings'])
        self.assertEqual([], result['attachments'])
        out = self.root / 'public' / result['slug']
        html = (out / 'index.html').read_text()
        # Page body has no base64 image payloads; CSS/JS remain inlined.
        self.assertNotIn('data:image/jpeg;base64,', html)
        self.assertNotIn('data:image/png;base64,', html)
        self.assertIn('<style>', html)
        self.assertIn('<script type="module">', html)
        self.assertEqual(b'\xff\xd8\xffPHOTO', (out / 'photo #1.jpg').read_bytes())
        self.assertIn('src="photo%20%231.jpg"', html)
        chart_files = sorted(p.name for p in out.glob('chart-*.png'))
        self.assertEqual(2, len(chart_files))
        self.assertEqual({b'\x89PNG_A', b'\x89PNG_B'}, {(out / n).read_bytes() for n in chart_files})
        # Zoom link <a href="subA/chart.png"> rewrites to the extracted flat member.
        a_member = next(n for n in chart_files if (out / n).read_bytes() == b'\x89PNG_A')
        self.assertIn(f'href="{a_member}"', html)
        self.assertIn(f'src="{a_member}"', html)
        # Commented-out image is never shipped.
        self.assertFalse((out / 'secret.png').exists())
        self.assertNotIn(b'NOPE', b''.join(p.read_bytes() for p in out.iterdir() if p.is_file()))

    def test_remote_v1_gated_ships_separate_image_files_while_v0_falls_back_to_html_b64(self):
        import base64
        (self.share / 'hero.jpg').write_bytes(b'\xff\xd8\xffHERO')
        (self.share / 'doc.html').write_text('<title>Gated</title><img src="hero.jpg">')

        # Contract v1 gated receiver -> files map with index.html + hero.jpg
        v1 = self.load(
            STATIONDESK_PUBLISH_PUBLIC_MODE='remote',
            STATIONDESK_PUBLISH_INGEST_URL='https://ingest.example.test',
            STATIONDESK_PUBLISH_TOKEN='tok',
        )
        v1_payloads = []
        def fake_v1(method, ep, body=None, timeout=20):
            if ep == '/health':
                return {'ok': True, 'public_contract': {'supported_versions': ['0', '1'], 'modes': ['open', 'gated']}}
            if ep.startswith('/list'):
                return {'ok': True, 'items': []}
            v1_payloads.append(body)
            return {'ok': True, 'result': {'slug': body['slug'], 'expiry': 1900000000, 'ttl_hours': 24}}
        v1._ingest = fake_v1
        ok, res = v1.publish_public('doc.html', 24, self.OWNER, mode='gated', password='pw')
        self.assertTrue(ok, res)
        sent = v1_payloads[-1]
        self.assertEqual('1', sent['contract_version'])
        self.assertEqual({'index.html', 'hero.jpg'}, set(sent['files']))
        self.assertEqual(b'\xff\xd8\xffHERO', base64.b64decode(sent['files']['hero.jpg']))
        self.assertNotIn(b'data:image/jpeg;base64,', base64.b64decode(sent['files']['index.html']))

        # Legacy v0 receiver -> single html_b64 with inline data URI
        v0 = self.load(
            STATIONDESK_PUBLISH_PUBLIC_MODE='remote',
            STATIONDESK_PUBLISH_INGEST_URL='https://ingest.example.test',
            STATIONDESK_PUBLISH_TOKEN='tok',
        )
        v0_payloads = []
        def fake_v0(method, ep, body=None, timeout=20):
            if ep == '/health':
                return {'ok': True}
            if ep.startswith('/list'):
                return {'ok': True, 'items': []}
            v0_payloads.append(body)
            return {'ok': True, 'result': {'slug': body['slug'], 'expiry': 1900000000, 'ttl_hours': 24}}
        v0._ingest = fake_v0
        ok, res = v0.publish_public('doc.html', 24, self.OWNER)
        self.assertTrue(ok, res)
        sent0 = v0_payloads[-1]
        self.assertIn('html_b64', sent0)
        self.assertNotIn('files', sent0)
        self.assertIn(b'data:image/jpeg;base64,', base64.b64decode(sent0['html_b64']))

    def test_bundle_plan_tracks_image_digest_and_keeps_bundle_list_html_only(self):
        app = self.load()
        (self.share / 'fig.png').write_bytes(b'\x89PNG_V1')
        (self.share / 'entry.html').write_text('<title>Entry</title><a href="other.html">o</a><img src="fig.png">')
        (self.share / 'other.html').write_text('<title>Other</title><img src="fig.png">')

        ok, plan = app.plan_bundle('entry.html', owner=self.OWNER)
        self.assertTrue(ok, plan)
        docs = [d['name'] for d in plan['docs']]
        # Modifying the image after planning invalidates the plan digest.
        (self.share / 'fig.png').write_bytes(b'\x89PNG_V2')
        ok_mut, err_mut = app.publish_public('entry.html', 24, self.OWNER, docs=docs, plan_id=plan['plan_id'])
        self.assertFalse(ok_mut)
        self.assertIn('source changed', err_mut)

        # Fresh plan with unchanged image publishes cleanly and reports only HTML members in result['bundle'].
        ok, plan2 = app.plan_bundle('entry.html', owner=self.OWNER)
        self.assertTrue(ok, plan2)
        ok_pub, result = app.publish_public('entry.html', 24, self.OWNER, docs=docs, plan_id=plan2['plan_id'])
        self.assertTrue(ok_pub, result)
        self.assertEqual(['index.html', 'other.html'], result['bundle'])
        out = self.root / 'public' / result['slug']
        self.assertEqual(b'\x89PNG_V2', (out / 'fig.png').read_bytes())

    def test_oversized_image_fails_before_reading_file_bytes(self):
        app = self.load()
        (self.share / 'huge.png').write_bytes(b'12345')
        (self.share / 'doc.html').write_text('<title>T</title><img src="huge.png">')
        opened = []
        real_open = open
        def tracking_open(path, *args, **kwargs):
            opened.append(Path(str(path)).name)
            return real_open(path, *args, **kwargs)
        with patch.object(app, 'MAX_BUNDLE_MEMBER_BYTES', 4), patch('builtins.open', tracking_open):
            ok, err = app.publish_public('doc.html', 24, self.OWNER)
        self.assertFalse(ok)
        self.assertIn('per-file limit', err)
        self.assertNotIn('huge.png', opened)


if __name__ == '__main__':
    unittest.main()
