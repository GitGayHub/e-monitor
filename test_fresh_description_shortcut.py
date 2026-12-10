"""Offline checks for the unpublished freshness-preserving browser shortcut."""
import sys
import unittest
from unittest.mock import Mock, MagicMock, patch

import monitor


class FreshDescriptionShortcutTests(unittest.TestCase):
    item = '123456789012'
    source = 'https://itm.ebaydesc.com/itmdesc/' + item
    old = '<p>Complete working phone.</p>'
    changed = '<p>The display is broken and the phone is defective.</p>'
    quote = ('<h1>Samsung Galaxy S24 Ultra</h1><div class="x-price-primary">EUR 380,00</div>'
             '<div class="ux-labels-values--shipping">Versand: EUR 6,19</div>')

    def run_browser(self, fresh, source=None, iframe=False, html=None):
        page = Mock(); page.url = 'https://www.ebay.de/itm/' + self.item
        page.content.return_value = self.quote if html is None else html
        page.locator.return_value.count.return_value = int(iframe)
        page.locator.return_value.scroll_into_view_if_needed.side_effect = TimeoutError('offline')
        browser = Mock(); browser.new_page.return_value = page
        runtime = Mock(); runtime.chromium.launch.return_value = browser
        context = MagicMock(); context.__enter__.return_value = runtime
        module = Mock(); module.sync_playwright.return_value = context
        with patch.dict(sys.modules, {'playwright.sync_api': module}), \
             patch.dict('os.environ', {'EBAY_HTML_PLAYWRIGHT': '1'}), \
             patch.object(monitor, '_fetch_fresh_seller_description', return_value=fresh) as refresh:
            result = monitor._fetch_item_details_browser(self.item, known_description=self.old,
                known_description_source=self.source if source is None else source)
        browser.close.assert_called_once()
        return result, refresh, page

    def test_seller_edit_uses_fresh_defective_text_not_previous_working_text(self):
        result, refresh, page = self.run_browser(self.changed)
        self.assertIn('display is broken', result['description'])
        self.assertNotIn('Complete working phone', result['description'])
        self.assertTrue(monitor._is_description_blocked(result['description'], 'phones'))
        refresh.assert_called_once_with(self.source, self.item)
        page.locator.return_value.scroll_into_view_if_needed.assert_not_called()

    def test_unavailable_refresh_never_accepts_previous_description(self):
        result, refresh, page = self.run_browser(None)
        self.assertIsNone(result); refresh.assert_called_once()
        page.locator.return_value.scroll_into_view_if_needed.assert_called_once()

    def test_incomplete_quote_or_existing_iframe_does_not_trigger_extra_request(self):
        for iframe, html in ((True, self.quote), (False, '<h1>No price</h1>')):
            with self.subTest(iframe=iframe):
                result, refresh, page = self.run_browser(self.changed, iframe=iframe, html=html)
                self.assertIsNone(result); refresh.assert_not_called()
                page.locator.return_value.scroll_into_view_if_needed.assert_called_once()

    def test_missing_source_keeps_original_fallback(self):
        result, refresh, page = self.run_browser(self.changed, source='')
        self.assertIsNone(result); refresh.assert_not_called()
        page.locator.return_value.scroll_into_view_if_needed.assert_called_once()

    def test_fresh_fetch_refuses_untrusted_url_redirect_challenge_and_failure(self):
        for url in ('https://evil.invalid/collect', 'https://itm.ebaydesc.com/itmdesc/999999999999'):
            with self.subTest(url=url), patch.object(monitor, '_get_ebay_session') as session:
                self.assertIsNone(monitor._fetch_fresh_seller_description(url, self.item)); session.assert_not_called()
        for code, final, body in ((302, self.source, self.old), (200, 'https://evil.invalid/collect', self.old),
                                  (200, self.source, '<title>Pardon Our Interruption</title>'), (503, self.source, '')):
            with self.subTest(code=code, final=final):
                session = Mock(); session.get.return_value = Mock(status_code=code, url=final, text=body)
                with patch.object(monitor, '_get_ebay_session', return_value=session):
                    self.assertIsNone(monitor._fetch_fresh_seller_description(self.source, self.item))
                session.get.assert_called_once(); self.assertFalse(session.get.call_args.kwargs['allow_redirects'])

    def test_fresh_fetch_accepts_only_same_item_and_nonempty_text(self):
        session = Mock(); session.get.return_value = Mock(status_code=200, url=self.source, text=self.changed)
        with patch.object(monitor, '_get_ebay_session', return_value=session):
            self.assertEqual(self.changed, monitor._fetch_fresh_seller_description(self.source, self.item))
        self.assertFalse(session.get.call_args.kwargs['allow_redirects'])
        self.assertLessEqual(session.get.call_args.kwargs['timeout'], 2)
        self.assertEqual('no-cache', session.get.call_args.kwargs['headers']['Cache-Control'])

    def test_fresh_fetch_does_not_start_when_pass_has_no_budget(self):
        from ebay_access import MonitorPassBudget
        token = MonitorPassBudget.current.set(MonitorPassBudget(0))
        try:
            with patch.object(monitor, '_get_ebay_session') as session:
                self.assertIsNone(monitor._fetch_fresh_seller_description(self.source, self.item))
                session.assert_not_called()
        finally:
            MonitorPassBudget.current.reset(token)

    def test_source_reference_requires_this_item_and_a_trusted_host(self):
        valid = f'<iframe id="desc_ifr" src="{self.source}"></iframe>'
        wrong = '<iframe id="desc_ifr" src="https://itm.ebaydesc.com/itmdesc/999999999999"></iframe>'
        self.assertEqual(self.source, monitor._own_description_reference(valid, self.item))
        self.assertIsNone(monitor._own_description_reference(wrong, self.item))
        self.assertIsNone(monitor._own_description_reference('<div id="desc_div">text</div>', self.item))

    def test_html_path_passes_only_the_verified_reference_to_browser(self):
        html = f'<title>synthetic</title><iframe id="desc_ifr" src="{self.source}"></iframe>'
        response = Mock(status_code=200, text=html, url='https://www.ebay.de/itm/'+self.item)
        session = Mock(); session.get.return_value = response
        partial = {'description': self.old, 'htmlMoneyIncomplete': True}
        with patch.object(monitor, '_ebay_active_host', 'ebay.de'), \
             patch.object(monitor, '_get_ebay_session', return_value=session), \
             patch.object(monitor, '_parse_item_details_html', return_value=partial), \
             patch.object(monitor, '_fetch_item_details_browser', return_value=None) as browser:
            self.assertEqual(partial, monitor._fetch_item_details_html(self.item))
        browser.assert_called_once_with(self.item, known_description=self.old, known_description_source=self.source)
