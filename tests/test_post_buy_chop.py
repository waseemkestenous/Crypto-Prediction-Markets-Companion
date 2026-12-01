import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
import post_buy_chop as chop
import order_settings as settings
import robinhood_target as rh


class PostBuyChopTests(unittest.TestCase):
    def setUp(self):
        self.start=datetime.now(timezone.utc)-timedelta(minutes=3)
        self.end=self.start+timedelta(minutes=15)
        self.now=self.start+timedelta(minutes=3)
        self.entry=self.start+timedelta(seconds=60)
        self.config=dict(settings.POST_BUY_CHOP_DEFAULTS,enabled=True)
        self.purchase={'status':'filled','target':100,'direction':'DOWN / BELOW','contracts':5,
                       'attempted_at':self.entry.isoformat(),'filled_at':self.entry.isoformat(),
                       'execution_price_cents':50,'purchase_rule':'force_buy'}

    def points(self, pairs, contract=False):
        return [dict(observed_at=(self.start+timedelta(seconds=sec)).isoformat(),target=100,
                     **{'yes_cents' if contract else 'price':value}) for sec,value in pairs]

    def measure(self, points, contract=False, purchase=None):
        return chop.measure(purchase or self.purchase, [] if contract else points,points if contract else [],
                            self.start,self.end,self.now,dict(self.config,source='contract_yes' if contract else 'bitcoin'))

    def prediction(self):
        return {'target':100,'purchase':copy.deepcopy(self.purchase),
                'post_buy_chop':{'count':3,'source':'bitcoin','purchase_token':self.purchase['attempted_at']},
                'order_settings':dict(settings.DEFAULTS,post_buy_chop_exit=self.config,
                                     stop_loss=dict(settings.STOP_LOSS_DEFAULTS,enabled=False))}

    def test_only_post_fill_crossings_count_and_touches_are_ignored(self):
        points=self.points([(0,99),(10,101),(20,99),(50,101),(61,99),(65,100),(70,101),(75,99)])
        result=self.measure(points)
        self.assertEqual(result['count'],3);self.assertTrue(result['armed'])
        new_purchase=dict(self.purchase,filled_at=(self.start+timedelta(seconds=72)).isoformat(),
                          attempted_at='new-token')
        result=self.measure(points,purchase=new_purchase)
        self.assertEqual(result['count'],1);self.assertFalse(result['armed'])

    def test_gaps_future_wrong_contract_and_unfilled_do_not_create_crossings(self):
        self.assertEqual(self.measure(self.points([(50,101),(90,99),(200,101)]))['count'],0)
        points=self.points([(50,51),(61,49),(65,51),(70,49)],True)
        self.assertEqual(self.measure(points,True)['count'],3)
        points[-1]['target']=101
        self.assertEqual(self.measure(points,True)['count'],2)
        for status in ('submitted','attempted','cancelled'):
            self.assertFalse(self.measure(self.points([(50,101),(61,99)]),purchase=dict(self.purchase,status=status))['armed'])

    def test_profit_threshold_includes_both_fees_and_applies_to_force_buy(self):
        p=self.prediction()
        # 50c entry + 1.94c buy fee + 1.94c sell fee + 10c net = 63.88c bid.
        self.assertTrue(rh.post_buy_chop_matches(p,63.88,self.start,self.end,self.now))
        self.assertFalse(rh.post_buy_chop_matches(p,63.87,self.start,self.end,self.now))
        self.assertTrue(rh.sale_conditions_match(p,64,self.start,self.end,self.now))
        for changes in ({'count':2},{'source':'contract_yes'},{'purchase_token':'old'}):
            q=copy.deepcopy(p);q['post_buy_chop'].update(changes)
            self.assertFalse(rh.post_buy_chop_matches(q,90,self.start,self.end,self.now))
        p['purchase']['close_order']={'status':'submitted'}
        self.assertFalse(rh.post_buy_chop_matches(p,90,self.start,self.end,self.now))

    def test_review_rechecks_profit_and_count_and_records_independent_reason(self):
        p=self.prediction();p['purchase']['direction']='UP / ABOVE'
        submit,review,record,page=Mock(),Mock(),Mock(return_value=True),Mock()
        review.inner_text.return_value='Order Summary Yes · $100 or above Contracts 5 Limit Price 64¢ Time in Force Immediate or cancel'
        with patch.object(rh,'close_review_controls',return_value=[(submit,review)]),patch.object(rh,'observe_close_receipt'):
            self.assertTrue(rh.submit_close_review(page,'BTC',self.start,self.end,p,Mock(),record,lambda *a:copy.deepcopy(p),5,64))
            close=record.call_args_list[0].args[3]['close_order']
            self.assertEqual(close['reason'],'post_buy_chop');self.assertEqual(close['post_buy_chop']['count'],3)
            submit.click.assert_called_once()
            submit.reset_mock();p['post_buy_chop']['count']=2
            self.assertFalse(rh.submit_close_review(page,'BTC',self.start,self.end,p,Mock(),record,lambda *a:copy.deepcopy(p),5,64))
            submit.click.assert_not_called()

    def test_virtual_exit_uses_the_same_trigger_and_does_not_touch_browser(self):
        p=self.prediction();p['purchase']['test_mode']=True
        p['purchase']['stop_loss_peak_bid_cents']=70
        p['contract_prices']={'no_cents':64}
        record=Mock(return_value=True)
        self.assertTrue(rh.prepare_virtual_close('BTC',self.start,self.end,p,lambda *a:p,Mock(),record))
        self.assertEqual(record.call_args_list[0].args[3]['close_order']['reason'],'post_buy_chop')
        self.assertEqual(record.call_args_list[1].args[3]['close_order']['status'],'filled')

    def test_ui_sync_save_and_old_page_settings_preservation(self):
        import app
        from playwright.sync_api import sync_playwright
        config=settings.validate(dict(settings.DEFAULTS,post_buy_chop_exit=dict(self.config,source='contract_yes',crossings=5)))
        with patch.dict(app.ORDER_SETTINGS,post_buy_chop_exit=config['post_buy_chop_exit']),patch.object(settings,'save'):
            old=dict(config);old.pop('post_buy_chop_exit')
            response=app.app.test_client().post('/api/order-settings',json=old)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json['order_settings']['post_buy_chop_exit']['crossings'],5)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='chrome',headless=True)
            page=browser.new_page();page.set_content(app.HTML)
            page.evaluate('s=>syncOrderSettings({order_settings:s})',config)
            self.assertTrue(page.locator('#postBuyChopEnabled').is_checked())
            self.assertEqual(page.locator('#postBuyChopCount').input_value(),'5')
            self.assertEqual(page.locator('#postBuyChopSource').input_value(),'contract_yes')
            page.evaluate("()=>{window.fetch=async(url,options)=>{if(options?.body)window.savedSettings=JSON.parse(options.body);return {ok:true,json:async()=>({ok:true})}}}")
            page.evaluate('saveOrderSettings()')
            self.assertEqual(page.evaluate('window.savedSettings.post_buy_chop_exit'),config['post_buy_chop_exit'])
            browser.close()

    def test_strict_settings_validation(self):
        self.assertFalse(settings.validate(settings.DEFAULTS)['post_buy_chop_exit']['enabled'])
        for changes in ({'enabled':1},{'source':'bad'},{'crossings':True},{'crossings':0},
                        {'crossings':1.5},{'profit_per_ct_cents':float('nan')},{'time_in_force':'bad'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                settings.validate(dict(settings.DEFAULTS,post_buy_chop_exit=dict(self.config,**changes)))
