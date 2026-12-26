"""The agent browser dock is hidden on touch devices so it neither pushes the app nor blocks the composer."""
import json
from pathlib import Path
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

PASEO = Path(__file__).parents[1] / 'apps/paseo'
# Expo's shell fills its viewport. The last control stands in for send/stop.
PAGE = '''<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<style>html,body{width:100%;height:100%;margin:0;overflow:hidden}
#root{display:flex;flex:1;min-height:0;height:100%;flex-direction:column;justify-content:space-between}
footer{display:flex;align-items:end;padding:16px}textarea{flex:1}button{height:36px}
</style><link rel="stylesheet" href="/stationdesk-paseo.css">
<div id="root"><header>Session</header><footer><textarea aria-label="Message"></textarea>
<button onclick="window.sent=(window.sent||0)+1">Send</button></footer></div>
<script src="/browse-view-client.js"></script>'''


@unittest.skipIf(sync_playwright is None, 'Playwright is not installed')
class MobileDockTests(unittest.TestCase):
    def test_mobile_hides_agent_dock_without_pushing_header(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 402, 'height': 720}, is_mobile=True, has_touch=True)
            page.set_default_timeout(4000)
            files = {'/stationdesk-paseo.css': ('text/css', (PASEO / 'browser.css').read_text()),
                     '/browse-view-client.js': ('application/javascript', (PASEO / 'browse-host/web/browse-view-client.js').read_text())}
            def serve(route):
                path = route.request.url.removeprefix('https://station.test')
                mime, data = files.get(path, ('text/html', PAGE))
                route.fulfill(content_type=mime + '; charset=utf-8', body=data)
            page.route('**/*', serve)
            roster = []
            page.route_web_socket('**/browse-view/roster', lambda ws: roster.append(ws))
            page.goto('https://station.test/')
            dock = page.locator('#paseo-agent-dock')
            chip = page.locator('.paseo-agent-chip')
            self.assertTrue(chip.is_hidden())
            snapshot = json.dumps(dict(type='snapshot', tabs=[dict(browserId='browser-1', url='https://example.org')]))
            roster[0].send(snapshot)
            page.wait_for_function('() => document.querySelector(".paseo-agent-chip")?.textContent === "Agent · 1"')
            for width, height in ((402, 720), (402, 340), (852, 393)):
                with self.subTest(width=width, height=height):
                    page.set_viewport_size(dict(width=width, height=height))
                    self.assertTrue(dock.is_hidden())
                    self.assertTrue(chip.is_hidden())
                    self.assertEqual(0, page.locator('header').bounding_box()['y'])
                    page.get_by_role('textbox').tap()
                    self.assertTrue(page.get_by_role('textbox').evaluate('e => document.activeElement === e'))
                    sent = page.evaluate('window.sent || 0')
                    page.locator('footer button').tap()
                    self.assertEqual(sent + 1, page.evaluate('window.sent'))
            # Narrow desktop windows keep the original mouse layout.
            desktop = browser.new_page(viewport=dict(width=700, height=800))
            desktop.route('**/*', serve)
            desktop.route_web_socket('**/browse-view/roster', lambda ws: ws.send(snapshot))
            desktop.goto('https://station.test/')
            desktop_dock = desktop.locator('#paseo-agent-dock')
            desktop_dock.wait_for()
            self.assertEqual('fixed', desktop_dock.evaluate('e => getComputedStyle(e).position'))
            bounds = desktop_dock.bounding_box()
            self.assertEqual(684, bounds['x'] + bounds['width'])
            self.assertEqual(784, bounds['y'] + bounds['height'])
            browser.close()
