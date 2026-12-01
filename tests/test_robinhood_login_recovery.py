import unittest
from unittest.mock import Mock, patch, call
from datetime import datetime,timedelta
import robinhood_target as rh


class LoginRecoveryTests(unittest.TestCase):
    def run_loop(self, iterations, open_browser, **patches):
        stop=Mock();stop.is_set.side_effect=[False]*iterations+[True]
        now=datetime.now().astimezone()
        snapshot=Mock(return_value=('BTC',now,now+timedelta(minutes=15),True,False))
        report=Mock();get_prediction=Mock();record=Mock();accept=Mock()
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(patch('playwright.sync_api.sync_playwright'))
            launched=stack.enter_context(patch.object(rh,'open_robinhood_browser',side_effect=open_browser))
            stack.enter_context(patch.object(rh,'startup_event_url',return_value='https://robinhood.com/events/test'))
            for name,value in patches.items():stack.enter_context(patch.object(rh,name,return_value=value))
            rh.browser_loop(stop,snapshot,accept,report,get_prediction,record,headless=True)
        get_prediction.assert_not_called();record.assert_not_called();accept.assert_not_called()
        return launched,report

    def page(self,url):
        p=Mock();p.url=url;p.is_closed.return_value=False
        return p

    def test_login_shows_same_profile_then_hides_after_success(self):
        hidden,visible,resumed=Mock(),Mock(),Mock()
        launched,report=self.run_loop(2,[(hidden,self.page('https://robinhood.com/login')),
            (visible,self.page('https://robinhood.com/')),(resumed,self.page('https://robinhood.com/events/test'))],
            browser_needs_login=True,browser_login_complete=True,desktop_browser_environment={'DISPLAY':':0'})
        self.assertEqual([c.args[1] for c in launched.call_args_list],[True,False,True])
        hidden.close.assert_called_once();visible.close.assert_called_once();resumed.close.assert_called_once()
        self.assertTrue(any('Browser hidden' in c.args[0] for c in report.call_args_list))

    def test_without_desktop_waits_headless_without_stopping_app(self):
        context=Mock()
        launched,report=self.run_loop(1,[(context,self.page('https://robinhood.com/login'))],
            browser_needs_login=True,desktop_browser_environment=None)
        self.assertEqual(launched.call_count,1)
        self.assertIn('waiting for a desktop session',report.call_args.args[0])

    def test_mfa_does_not_hide_browser_until_login_complete(self):
        hidden,visible=Mock(),Mock()
        launched,report=self.run_loop(2,[(hidden,self.page('https://robinhood.com/login')),
            (visible,self.page('https://robinhood.com/challenge'))],
            browser_needs_login=True,browser_login_complete=False,desktop_browser_environment={'DISPLAY':':0'})
        self.assertEqual([c.args[1] for c in launched.call_args_list],[True,False])
        self.assertIn('complete sign-in',report.call_args.args[0])

    def test_failed_gui_launch_restores_headless_browser(self):
        hidden,resumed=Mock(),Mock()
        launched,report=self.run_loop(1,[(hidden,self.page('https://robinhood.com/login')),
            RuntimeError('display not available'),(resumed,self.page('https://robinhood.com/login'))],
            browser_needs_login=True,desktop_browser_environment={'DISPLAY':':0'})
        self.assertEqual([c.args[1] for c in launched.call_args_list],[True,False,True])
        self.assertIn('could not open the desktop browser',report.call_args.args[0])

    def test_success_requires_robinhood_and_visible_account_menu(self):
        page=self.page('https://robinhood.com/challenge')
        page.locator.return_value.inner_text.return_value='Enter your verification code'
        page.get_by_text.return_value.all.return_value=[]
        self.assertTrue(rh.browser_needs_login(page))
        self.assertFalse(rh.browser_login_complete(page))
        page.url='https://robinhood.com/'
        control=Mock();control.is_visible.return_value=True
        page.get_by_text.return_value.all.return_value=[control]
        self.assertTrue(rh.browser_login_complete(page))
        page.url='https://example.com/'
        self.assertFalse(rh.browser_login_complete(page))
