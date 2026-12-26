"""Drive the shipped account list, sheet and Porthole menu against a stub account API."""
import json
import os
from pathlib import Path
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

WEB = Path(__file__).parents[1] / 'hub/web'
SHOTS = os.environ.get('STATIONDESK_SHOTS')
FLOWS = {
    'claude': dict(url='https://claude.com/cai/oauth/authorize?code=true', code=None, input='code'),
    'codex': dict(url='https://auth.openai.com/codex/device', code='PEFB-WHRWW', input=None),
    'opencode': dict(url=None, code=None, input='key'),
    'agy': dict(url='https://accounts.google.com/o/oauth2/auth?x=1', code=None, input='code'),
}


def status(**overrides):
    rows = dict(
        claude=dict(id='claude', installed=True, logged_in=True, status='logged_in', plan='Max', email='owner@example.com'),
        codex=dict(id='codex', installed=True, logged_in=False, status='logged_out'),
        opencode=dict(id='opencode', installed=True, logged_in=True, status='logged_in', credentials=1, providers=['OpenAI']),
        agy=dict(id='agy', installed=True, logged_in=None, status='unsupported'))
    for agent, row in overrides.items():
        rows[agent] = rows[agent] | row
    return dict(agents=list(rows.values()), known=['claude', 'codex'], needs_login=False, status='critical',
                notice=dict(level='crit', kind='signed-out', agent='codex'))


@unittest.skipIf(sync_playwright is None, 'Playwright is not installed')
class AccountsBrowserTests(unittest.TestCase):
    def open(self, browser, url, width=1280, account_panel=None, hub_url=None, session_scope=False):
        page = browser.new_page(viewport={'width': width, 'height': 860})
        state = dict(status=status(), actions=[], waiting=True)
        if account_panel:
            state['status']['account_panel'] = account_panel
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(request):
            path = request.request.url.split('://', 1)[1].split('/', 1)[1].split('?', 1)[0]
            if path == 'accounts/status.json':
                return request.fulfill(json=state['status'])
            if path == 'accounts/action':
                body = json.loads(request.request.post_data)
                state['actions'].append(body)
                reply = dict(ok=True)
                if body['action'] == 'login':
                    reply |= FLOWS[body['agent']]
                if body['action'] == 'check':
                    reply |= dict(running=state.get('running', True), waiting=state['waiting'])
                return request.fulfill(json=reply)
            if path == 'accounts/':
                path = 'accounts.html'
            elif path == 'app/':
                hub = f' data-hub-url="{hub_url}"' if hub_url else ''
                scope = ' data-account-scope="session"' if session_scope else ''
                return request.fulfill(body=f'<body style="background:#0f141c"><script src="/assets/porthole.js"{hub}{scope}></script></body>',
                                       content_type='text/html; charset=utf-8')
            elif path in ('', 'hub/'):
                path = 'index.html'
            elif not path.startswith('assets/'):
                return request.fulfill(status=404, body='')
            file = WEB / path
            kind = {'.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml'}.get(file.suffix, 'text/html')
            request.fulfill(body=file.read_bytes(), content_type=kind + '; charset=utf-8')

        page.route('**/*', route)
        page.add_init_script("localStorage.setItem('stationdesk-language','ko')")
        page.goto(url)
        return page, state, errors

    def shot(self, page, name):
        if SHOTS:
            page.wait_for_timeout(400)
            page.screenshot(path=f'{SHOTS}/{name}.png')

    def sent(self, state, action):
        return [a for a in state['actions'] if a['action'] == action]

    def test_settings_list_confirms_logout_and_codex_finishes_without_a_terminal(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/')
            page.click('#settings-open')
            rows = page.locator('#set-accounts .acc-row')
            rows.first.wait_for()
            self.assertEqual(4, rows.count())
            self.assertIn('Max · owner@example.com', rows.nth(0).inner_text())
            self.assertIn('다시 로그인', rows.nth(1).inner_text())
            self.assertIn('OpenAI', rows.nth(2).inner_text())
            # agy cannot report its state, so it offers both actions.
            self.assertEqual(['로그인', '로그아웃'], rows.nth(3).locator('button').all_inner_texts())
            self.assertEqual('1개 다시 로그인 필요', page.inner_text('#set-acc-sum'))
            self.shot(page, 'settings')

            rows.nth(0).get_by_role('button', name='로그아웃').click()
            self.assertIn('이 박스에서만', rows.nth(0).inner_text())
            self.shot(page, 'settings-confirm')
            rows.nth(0).get_by_role('button', name='취소').click()
            self.assertEqual([], state['actions'])

            # Escape closes only the sheet, stops the hidden sign-in and returns focus.
            rows.nth(1).get_by_role('button', name='로그인').click()
            page.locator('.acc-code').wait_for()
            self.assertEqual('acc-x', page.evaluate('document.activeElement.className'))
            page.keyboard.press('Escape')
            self.assertEqual(0, page.locator('.acc-veil').count())
            self.assertFalse(page.locator('#settings-panel').is_hidden())
            self.assertEqual('codex', page.evaluate('document.activeElement.closest(".acc-row").dataset.agent'))
            page.wait_for_timeout(200)
            self.assertEqual([dict(agent='codex', action='cancel')], self.sent(state, 'cancel'))

            rows.nth(1).get_by_role('button', name='로그인').click()
            code = page.locator('.acc-code')
            code.wait_for()
            self.assertEqual('PEFB-WHRWW', code.inner_text())
            self.assertEqual('https://auth.openai.com/codex/device', page.locator('a.acc-open').get_attribute('href'))
            self.assertEqual(0, page.locator('iframe').count())
            self.shot(page, 'sheet-codex')
            state['status'] = status(codex=dict(logged_in=True, status='logged_in', method='ChatGPT'))
            page.get_by_text('로그인되었습니다').wait_for(timeout=8000)
            self.assertIn('ChatGPT 계정', page.inner_text('.acc-done'))
            self.shot(page, 'sheet-done')
            page.get_by_role('button', name='완료').click()
            self.assertEqual(0, page.locator('.acc-veil').count())
            self.assertIn('ChatGPT 계정', rows.nth(1).inner_text())
            self.assertEqual(1, len(self.sent(state, 'cancel')))   # a finished sign-in is not cancelled
            self.assertEqual([], errors)
            browser.close()

    def test_claude_code_and_opencode_key_are_pasted_into_the_sheet(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/accounts/')
            state['status'] = status(claude=dict(logged_in=False, status='logged_out'))
            page.evaluate('StationDeskAccounts.load()')
            rows = page.locator('.acc-row')
            rows.nth(0).get_by_role('button', name='로그인').click()
            page.locator('a.acc-open').wait_for()
            self.assertEqual(FLOWS['claude']['url'], page.locator('a.acc-open').get_attribute('href'))
            self.shot(page, 'sheet-claude')
            page.fill('.acc-entry input', '  abc#123  ')
            page.keyboard.press('Enter')
            page.get_by_text('확인하는 중…').wait_for()
            self.assertEqual([dict(agent='claude', action='submit', value='abc#123')], self.sent(state, 'submit'))
            state['status'] = status()
            page.get_by_text('로그인되었습니다').wait_for(timeout=8000)
            page.get_by_role('button', name='완료').click()

            rows.nth(2).get_by_role('button', name='로그아웃').click()
            rows.nth(2).get_by_role('button', name='로그아웃').click()
            self.assertEqual([dict(agent='opencode', action='logout', value='OpenAI')], self.sent(state, 'logout'))

            state['status'] = status(opencode=dict(logged_in=False, status='logged_out', credentials=0, providers=[]))
            page.evaluate('StationDeskAccounts.load()')
            rows.nth(2).get_by_role('button', name='로그인').click()
            page.locator('select.acc-input').select_option('anthropic')
            page.fill('input[type=password]', 'sk-ant-test')
            self.shot(page, 'sheet-opencode')
            page.get_by_role('button', name='저장').click()
            page.get_by_text('저장하는 중…').wait_for()
            page.wait_for_timeout(300)
            self.assertIn(dict(agent='opencode', action='login', value='anthropic'), state['actions'])
            self.assertIn(dict(agent='opencode', action='submit', value='sk-ant-test'), state['actions'])
            state['status'] = status(opencode=dict(credentials=1, providers=['Anthropic']))
            state['running'] = False
            page.get_by_text('로그인되었습니다').wait_for(timeout=8000)
            page.get_by_role('button', name='완료').click()

            # Replacing a stored key keeps the count at one and still succeeds.
            state['running'] = True
            rows.nth(2).get_by_role('button', name='로그아웃').wait_for()
            page.evaluate("StationDeskAccounts.openSheet('opencode', 'login')")
            page.locator('select.acc-input').select_option('anthropic')
            page.fill('input[type=password]', 'sk-ant-new')
            page.get_by_role('button', name='저장').click()
            page.get_by_text('저장하는 중…').wait_for()
            page.wait_for_timeout(600)
            self.assertEqual(0, page.locator('.acc-error').count())
            state['running'] = False
            page.get_by_text('로그인되었습니다').wait_for(timeout=8000)
            self.assertEqual([], errors)
            browser.close()

    def test_a_sheet_opened_before_any_status_read_loads_it_first(self):
        # Dev Monitor opens the sheet from its own cards, before this module read anything.
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/')
            page.evaluate("StationDeskAccounts.openSheet('opencode', 'logout')")
            page.get_by_role('button', name='OpenAI 키 삭제').click()
            page.wait_for_timeout(300)
            self.assertEqual([dict(agent='opencode', action='logout', value='OpenAI')], self.sent(state, 'logout'))
            self.assertEqual([], errors)
            browser.close()

    def test_installed_subscription_panel_opens_from_each_app_origin(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            for width in (1280, 390):
                for origin in ('https://station.test', 'https://station.test:8449'):
                    with self.subTest(width=width, origin=origin):
                        panel = '/stationdesk-accounts/panel.html?p=accounts&embed=1'
                        page, state, errors = self.open(browser, origin + '/app/', width, panel,
                                                       hub_url='https://station.test')
                        page.click('#stationdesk-porthole')
                        button = page.get_by_role('button', name='구독 계정 Codex 로그아웃됨 · 다시 로그인')
                        button.wait_for()
                        self.assertEqual(0, page.get_by_role('button', name='로그아웃', exact=True).count())
                        button.click()
                        self.assertEqual('https://station.test' + panel, page.locator('iframe').get_attribute('src'))
                        self.assertEqual([], state['actions'])
                        self.assertEqual([], errors)
                        self.shot(page, f'subscriptions-{width}-{origin.rsplit(":", 1)[-1]}')
                        page.close()
            browser.close()

    def test_a_lit_ring_names_its_reason_on_the_subscription_row(self):
        # The row that lit the ring wears the ring's colour and says why; no heading of its own.
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/app/', 390, '/p')
            state['status']['notice'] = dict(level='warn', kind='quota', agent='claude', window='7d', use=91,
                                             reset='2026-11-09T04:59:59Z')
            page.reload()
            porthole = page.locator('#stationdesk-porthole')
            page.get_by_role('button', name='Claude 주간 사용량 91%', exact=False).wait_for()
            porthole.click()
            reason = page.get_by_text('Claude 주간 사용량 91% · 11월 9일', exact=False)
            reason.wait_for()
            self.assertEqual('rgb(230, 179, 77)', reason.evaluate('e => getComputedStyle(e).color'))
            hint = page.get_by_text('경로만 복사', exact=False)
            self.assertEqual('rgb(178, 182, 189)', hint.evaluate('e => getComputedStyle(e).color'))
            self.assertEqual(0, page.get_by_text('에이전트 계정', exact=True).count())
            porthole.hover()
            self.assertIsNone(porthole.get_attribute('title'))
            self.shot(page, 'porthole-lit-reason')
            del state['status']['account_panel']
            state['status']['notice'] = dict(level='warn', kind='unknown', agent='claude')
            page.reload()
            porthole.click()
            basic_reason = page.get_by_text('Claude 로그인 상태를 확인하지 못함', exact=True)
            basic_reason.wait_for()
            self.assertEqual('rgb(230, 179, 77)', basic_reason.evaluate('e => getComputedStyle(e).color'))
            self.assertEqual([], errors)
            browser.close()

    def test_legacy_grade_does_not_create_a_browser_notice(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/app/', 390, '/p')
            del state['status']['notice']
            state['status']['account_alert'] = dict(level='crit', reason='usage', use7d=100)
            page.reload()
            porthole = page.locator('#stationdesk-porthole')
            porthole.click()
            page.get_by_role('button', name='구독 계정', exact=True).wait_for()
            self.assertNotIn('100%', porthole.get_attribute('aria-label'))
            self.assertNotIn('rgb(224, 90, 90)', porthole.evaluate('e => e.style.boxShadow'))
            self.assertEqual([], errors)
            browser.close()

    def test_paseo_uses_only_the_focused_providers_notice(self):
        # Switch focus while the menu stays open and the same HTTP response is cached.
        spent = dict(level='crit', kind='quota', agent='codex', window='7d', use=100, exhausted=True)
        low = dict(level='warn', kind='quota', agent='agy', group='GEMINI MODELS', window='7d', use=90)
        red, yellow = 'rgb(224, 90, 90)', 'rgb(230, 179, 77)'
        focus = """agent => {
            if (agent) document.documentElement.dataset.stationdeskAccountAgent = agent;
            else delete document.documentElement.dataset.stationdeskAccountAgent;
            window.dispatchEvent(new Event('stationdesk:account-context-changed'));
        }"""
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/app/', 390, '/p', session_scope=True)
            # A mixed-version backend may still send a box notice. A healthy Claude
            # session must not inherit Codex 100%, even on its first render.
            state['status'].update(notice=spent, notices=dict(codex=spent, agy=low))
            page.reload()
            porthole = page.locator('#stationdesk-porthole')
            porthole.click()
            menu = page.get_by_role('button', name='구독 계정', exact=False)
            for agent, text, color in (
                ('codex', 'Codex 주간 사용량 100%', red),
                ('claude', None, None),
                ('agy', 'agy Gemini 주간 사용량 90%', yellow),
                ('unsupported-provider', None, None),
                ('codex', 'Codex 주간 사용량 100%', red),
                (None, None, None),
            ):
                with self.subTest(agent=agent):
                    page.evaluate(focus, agent)
                    if text:
                        reason = menu.get_by_text(text, exact=True)
                        reason.wait_for()
                        self.assertEqual(color, reason.evaluate('e => getComputedStyle(e).color'))
                        self.assertIn(color, porthole.evaluate('e => e.style.boxShadow'))
                        self.assertIn(text, porthole.get_attribute('aria-label'))
                    else:
                        self.assertEqual('구독 계정', menu.inner_text())
                        self.assertNotIn('사용량', porthole.get_attribute('aria-label'))
                        self.assertNotIn(red, porthole.evaluate('e => e.style.boxShadow'))
                        self.assertNotIn(yellow, porthole.evaluate('e => e.style.boxShadow'))
            # Without the company panel Paseo keeps its single built-in row.
            del state['status']['account_panel']
            claude = dict(level='warn', kind='quota', agent='claude', window='7d', use=96)
            state['status'].update(notice=None, notices=dict(claude=claude))
            page.reload()
            page.evaluate(focus, 'claude')
            porthole.click()
            built_in = page.get_by_role('button', name='에이전트 계정', exact=False)
            built_in.wait_for()
            self.assertEqual(0, page.get_by_text('1개 다시 로그인 필요', exact=True).count())
            built_in.get_by_text('Claude 주간 사용량 96%', exact=True).wait_for()
            built_in.click()
            self.assertEqual(1, page.locator('iframe').count())
            self.assertEqual([], errors)
            browser.close()

    def test_a_red_ring_names_a_spent_gemini_quota_and_a_dead_opencode_key(self):
        # agy and OpenCode were never named: a red ring over them read as Claude usage.
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/app/', 390, '/p')
            state['status']['agents'][1] |= dict(logged_in=True, status='logged_in')
            for notice, text in ((dict(level='crit', kind='quota', agent='agy', use=100, window='5h',
                                       group='GEMINI MODELS', reset='2026-11-26T05:00:00Z'),
                                  'agy Gemini 5시간 사용량 100% · 11월 26일'),
                                 (dict(level='crit', kind='quota', agent='opencode', use=95, window='monthly'),
                                  'OpenCode Go 월간 사용량 95%'),
                                 (dict(level='crit', kind='key-expired', agent='opencode'),
                                  'OpenCode Go 키 만료·구독 끊김 · 키 교체'),
                                 (dict(level='crit', kind='signed-out', agent='agy'),
                                  'agy (Gemini) 로그아웃됨 · 다시 로그인')):
                with self.subTest(kind=notice['kind'], agent=notice['agent']):
                    state['status']['notice'] = notice
                    page.reload()
                    page.get_by_role('button', name=text, exact=False).wait_for()
                    page.locator('#stationdesk-porthole').click()
                    # The menu re-renders on every poll, so wait on the live DOM, not one node.
                    page.wait_for_function("""t => [...document.querySelectorAll('div')].some(e =>
                        e.childElementCount === 0 && e.textContent.startsWith(t)
                        && getComputedStyle(e).color === 'rgb(224, 90, 90)')""", arg=text)
            self.assertEqual([], errors)
            browser.close()

    def test_a_red_ring_names_the_sign_out_not_a_busy_account(self):
        # Codex signed out (critical) while Claude is merely busy (warn): red names the sign-out.
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page, state, errors = self.open(browser, 'https://station.test/app/', 390, '/p')
            state['status']['account_alert'] = dict(level='warn', reason='usage', use7d=91, use5h=None,
                                                    reset7d=None, reset5h=None, thresholds=dict(warn7=88, crit7=93))
            page.reload()
            page.locator('#stationdesk-porthole').click()
            reason = page.get_by_text('Codex 로그아웃됨 · 다시 로그인', exact=True)
            reason.wait_for()
            self.assertEqual('rgb(224, 90, 90)', reason.evaluate('e => getComputedStyle(e).color'))
            self.assertEqual([], errors)
            browser.close()

    def test_porthole_menu_lists_accounts_and_logout_needs_a_click_in_the_panel(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            for width in (1280, 390):
                with self.subTest(width=width):
                    page, state, errors = self.open(browser, 'https://station.test/app/', width)
                    porthole = page.locator('#stationdesk-porthole')
                    porthole.wait_for()
                    porthole.click()
                    menu = page.get_by_text('에이전트 계정', exact=True).locator('xpath=../..')
                    menu.get_by_text('Max · owner@example.com').wait_for()
                    self.assertIn('Codex 로그아웃됨 · 다시 로그인', menu.inner_text())
                    self.shot(page, f'porthole-{width}')

                    # Opening the logout page signs nobody out; the click inside it does.
                    menu.get_by_role('button', name='로그아웃').first.click()
                    panel = page.frame_locator('iframe[src*="do=logout"]')
                    panel.get_by_role('button', name='로그아웃').wait_for()
                    self.assertEqual([], self.sent(state, 'logout'))
                    self.shot(page, f'porthole-logout-{width}')
                    panel.get_by_role('button', name='로그아웃').click()
                    page.wait_for_timeout(300)
                    self.assertEqual([dict(agent='claude', action='logout')], self.sent(state, 'logout'))
                    page.keyboard.press('Escape')

                    porthole.click()
                    menu.get_by_role('button', name='로그인').first.click()
                    panel = page.frame_locator('iframe[src*="do=login"]')
                    panel.locator('.acc-code').wait_for()
                    self.shot(page, f'porthole-panel-{width}')
                    self.assertEqual([], errors)
                    page.close()
            browser.close()


    def test_delayed_account_status_keeps_the_open_menu_and_last_action_reachable(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            pending = []
            source = (WEB / 'assets/porthole.js').read_bytes()
            def route(request):
                path = request.request.url.split('://', 1)[1].split('/', 1)[1]
                if path == 'accounts/status.json':
                    pending.append(request)
                elif path == 'assets/porthole.js':
                    request.fulfill(body=source, content_type='application/javascript; charset=utf-8')
                else:
                    request.fulfill(body='<body><script src="/assets/porthole.js"></script></body>'
                                    if path == '' else '<body></body>', content_type='text/html')
            page.route('**/*', route)
            page.add_init_script('''window.accountReads = 0;
                const json = Response.prototype.json;
                Response.prototype.json = async function () {
                    const value = await json.call(this);
                    if (this.url.endsWith('/accounts/status.json'))
                        setTimeout(() => window.accountReads++, 0);
                    return value;
                };''')
            page.goto('https://station.test/')
            page.click('#stationdesk-porthole')
            secret = page.get_by_text('Secret drop', exact=True)
            menu = secret.locator('../../..')
            before = menu.bounding_box()['height']
            self.assertEqual(2, len(pending))
            pending[1].fulfill(json=status() | dict(status='ok', notice=None))
            page.get_by_text('Claude Code', exact=True).wait_for()
            pending[0].fulfill(json=status())
            page.wait_for_function('window.accountReads === 2')
            self.assertNotIn('signed out', page.locator('#stationdesk-porthole').get_attribute('aria-label'))
            page.wait_for_function("""() => {
                const button = [...document.querySelectorAll('button')].find(b => b.textContent.startsWith('Secret drop'));
                return button && button.parentElement.getBoundingClientRect().bottom <= innerHeight - 8;
            }""")
            self.assertGreater(menu.bounding_box()['height'], before)
            self.assertLessEqual(secret.bounding_box()['y'] + secret.bounding_box()['height'], 844 - 8)
            self.shot(page, 'porthole-delayed-status')
            page.set_viewport_size({'width':390, 'height':320})
            page.wait_for_function("""() => {
                const button = [...document.querySelectorAll('button')].find(b => b.textContent.startsWith('Secret drop'));
                return button.parentElement.getBoundingClientRect().bottom <= 312;
            }""")
            self.assertGreater(menu.evaluate('e => e.scrollHeight'), menu.evaluate('e => e.clientHeight'))
            secret.click()
            self.assertEqual(1, page.locator('iframe[src$="devterm/secret.html"]').count())
            browser.close()

    def test_panel_timeout_recovers_on_late_load_and_offers_retry(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1280, 'height': 800})
            page.clock.install()
            pending_panels = []
            source = (WEB / 'assets/porthole.js').read_bytes()
            def route(request):
                path = request.request.url.split('://', 1)[1].split('/', 1)[1]
                if path == 'accounts/status.json':
                    request.fulfill(json=status() | dict(account_panel='/stationdesk-accounts/panel.html?p=accounts&embed=1'))
                elif path == 'assets/porthole.js':
                    request.fulfill(body=source, content_type='application/javascript; charset=utf-8')
                elif path.startswith('stationdesk-accounts/panel.html'):
                    pending_panels.append(request)
                else:
                    request.fulfill(body='<body><script src="/assets/porthole.js"></script></body>', content_type='text/html')
            page.route('**/*', route)
            page.goto('https://station.test/')
            page.click('#stationdesk-porthole')
            page.get_by_role('button', name='Subscription accounts', exact=False).click()
            page.wait_for_function('document.querySelector("iframe") !== null')
            self.assertEqual(1, len(pending_panels))
            page.clock.fast_forward(12000)
            note = page.get_by_text('The panel did not load within 12s:', exact=False)
            note.wait_for()
            retry = page.locator('button', has_text='Retry')
            header_retry = page.locator('button[aria-label="Retry"]')
            open_link = page.locator('a', has_text='Open in new tab')
            self.assertTrue(retry.is_visible())
            self.assertTrue(header_retry.is_visible())
            self.assertEqual('https://station.test/stationdesk-accounts/panel.html?p=accounts',
                             open_link.get_attribute('href'))
            self.assertEqual('none', page.locator('iframe').evaluate('e => e.style.display'))
            # Late 504 error still fires load, so header Retry must remain usable to recover.
            pending_panels.pop(0).fulfill(status=504, body='<body>504 Gateway Timeout</body>', content_type='text/html')
            page.frame_locator('iframe').get_by_text('504 Gateway Timeout').wait_for()
            self.assertTrue(header_retry.is_visible())
            with page.expect_request(lambda r: 'stationdesk-accounts/panel.html' in r.url):
                header_retry.click()
            self.assertEqual(1, len(pending_panels))
            pending_panels.pop(0).fulfill(body='<body>Panel ready</body>', content_type='text/html')
            page.frame_locator('iframe').get_by_text('Panel ready').wait_for()
            self.assertEqual('', page.locator('iframe').evaluate('e => e.style.display'))
            self.assertFalse(note.is_visible())
            # Trigger timeout again by reopening and verifying timeout-note Retry issues a fresh request.
            page.get_by_role('button', name='Close', exact=True).click()
            page.click('#stationdesk-porthole')
            page.get_by_role('button', name='Subscription accounts', exact=False).click()
            page.wait_for_function('document.querySelector("iframe") !== null')
            page.clock.fast_forward(12000)
            retry.wait_for()
            with page.expect_request(lambda r: 'stationdesk-accounts/panel.html' in r.url):
                retry.click()
            self.assertEqual(2, len(pending_panels))
            pending_panels[-1].fulfill(body='<body>Retried panel</body>', content_type='text/html')
            page.frame_locator('iframe').get_by_text('Retried panel').wait_for()
            page.clock.fast_forward(12000)
            self.assertFalse(note.is_visible())
            browser.close()


if __name__ == '__main__':
    unittest.main()
