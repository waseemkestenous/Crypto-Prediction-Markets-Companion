import copy
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
import order_settings as settings
import robinhood_target as rh
import app


class ReversePredictTests(unittest.TestCase):
    def prediction(self, yes=30, no=71):
        rule = copy.deepcopy(settings.REVERSE_PREDICT_DEFAULTS)
        rule['enabled'] = True
        config = settings.validate(dict(settings.DEFAULTS, primary_enabled=False, test_mode=True,
            require_final_live_agreement=True, min_model_agreement=4, fallbacks=[rule]))
        return {'target': 83000, 'order_settings': config,
                'contract_prices': {'yes_cents': yes, 'no_cents': no}}

    def test_price_side_without_any_predictions_and_strict_limits(self):
        for yes, no, expected in ((30,71,'UP / ABOVE'), (71,30,'DOWN / BELOW'),
                                   (35,66,None), (0,100,None), (30,30,None)):
            p = rh.fallback_prediction(self.prediction(yes,no),0)
            self.assertEqual(rh.purchase_direction(p),expected)
            self.assertTrue(rh.entry_consensus_allows(p))

    def test_price_rule_wait_message_reports_prices_without_model_agreement(self):
        now = datetime.now().astimezone()
        prediction = self.prediction(50,51)
        report, page = Mock(), Mock()
        self.assertFalse(rh.prepare_contract_form(page,'BTC',now-timedelta(minutes=2),
            now+timedelta(minutes=13),lambda *args:prediction,report,fallback=True))
        message = report.call_args.args[0]
        self.assertIn('Yes 50¢, No 51¢',message)
        self.assertIn('below 35¢',message)
        self.assertNotIn('models',message)
        self.assertEqual(page.mock_calls,[])

    def test_optional_directional_brti_gap_is_strict_and_rechecked(self):
        for side, sign in (('UP / ABOVE',1),('DOWN / BELOW',-1)):
            for threshold in (-30,0,30):
                rule = {'entry_mode':'price','min_distance_dollars':threshold}
                for offset in (-1,0,1):
                    p = {'target':83000,'brti_price':83000+sign*(threshold+offset)}
                    self.assertEqual(rh.price_fallback_gap_allows(p,rule,side),offset>0)
                self.assertFalse(rh.price_fallback_gap_allows({'target':83000},rule,side))
        self.assertTrue(rh.price_fallback_gap_allows({}, {'min_distance_dollars':None}, None))
        p = self.prediction()
        p['order_settings']['fallbacks'][0]['min_distance_dollars']=30
        p['brti_price']=83031
        expected=rh.fallback_prediction(p,0)
        rule=expected['order_settings']['fallbacks'][0]
        self.assertTrue(rh.buy_prediction_matches(expected,expected,rule))
        changed=dict(expected,brti_price=83030)
        self.assertFalse(rh.buy_prediction_matches(changed,expected,rule))

    def test_simulated_entry_and_captured_exits(self):
        now = datetime.now().astimezone()
        p = self.prediction()
        record = Mock(return_value=True)
        self.assertTrue(rh.prepare_contract_form(Mock(),'BTC',now-timedelta(minutes=2),now+timedelta(minutes=13),
            lambda *args:p,Mock(),record,fallback=True))
        trade = record.call_args_list[0].args[3]
        self.assertEqual(trade['contracts'],1)
        self.assertEqual(trade['conditions']['fallback']['name'],'RP')
        exits = rh.trade_exit_settings(dict(p,purchase=trade))
        self.assertTrue(exits['close_conditions']['enabled'])
        self.assertEqual(exits['close_conditions']['profit_per_ct_cents'],15)
        self.assertEqual(exits['close_conditions']['time_in_force'],'ioc')
        self.assertFalse(exits['stop_loss']['enabled'])

    def test_window_and_changed_side_stop_entries(self):
        now = datetime.now().astimezone()
        p = self.prediction()
        record = Mock()
        self.assertFalse(rh.prepare_contract_form(Mock(),'BTC',now-timedelta(minutes=9),now+timedelta(minutes=6),
            lambda *args:p,Mock(),record,fallback=True))
        record.assert_not_called()
        expected = rh.fallback_prediction(p,0)
        changed = rh.fallback_prediction(self.prediction(71,30),0)
        self.assertFalse(rh.buy_prediction_matches(changed,expected,expected['order_settings']['fallbacks'][0]))

    def test_backend_accepts_price_rule_with_global_consensus_enabled(self):
        now = datetime.now().astimezone()
        p = self.prediction()
        purchase = dict(status='attempted',purchase_rule='fallback',fallback_rule_number=1,
                        direction='UP / ABOVE',target=83000)
        with patch.object(app,'ORDER_SETTINGS',p['order_settings']), \
             patch.object(app,'robinhood_form_prediction',return_value=p), \
             patch.object(app,'current_buy_accuracy_guard',return_value={'allowed':True}), \
             patch.object(app,'current_buy_choppiness_guard',return_value={'allowed':True}), \
             patch.object(app.round_history,'get',return_value={'target':83000}), \
             patch.object(app.round_history,'upsert') as save:
            self.assertTrue(app._record_robinhood_purchase('BTC',now,now+timedelta(minutes=15),purchase))
            self.assertTrue(save.called)
            purchase['direction']='DOWN / BELOW'
            self.assertFalse(app._record_robinhood_purchase('BTC',now,now+timedelta(minutes=15),purchase))

class ReversePredictGtdTests(unittest.TestCase):
    def snapshot(self):
        rule = copy.deepcopy(settings.REVERSE_PREDICT_DEFAULTS)
        rule['close_conditions']['time_in_force'] = 'good_till_date'
        config = settings.validate(dict(settings.DEFAULTS, fallbacks=[rule]))
        purchase = dict(status='filled', target=83000, direction='UP / ABOVE', contracts=1,
            execution_price_cents=30, purchase_rule='fallback',
            conditions={'rule':'fallback','fallback':rule})
        return {'target':83000,'purchase':purchase,'order_settings':config}

    def test_gtd_waits_for_profitable_bid_then_submits_only_once(self):
        from playwright.sync_api import sync_playwright
        now=datetime.now().astimezone();start=now-timedelta(minutes=1);end=start+timedelta(minutes=15)
        prediction=self.snapshot();price=60
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='chrome',headless=True)
            page=browser.new_page()
            page.set_content('''<section><h3>Yes · $83,000 or above</h3>
                <label for="qty">Contracts <span>1 available</span></label><input id="qty" value="0">
                <label for="limit">Limit Price</label><div>Bid 25¢ · Ask 26¢</div><input id="limit" value="25">
                <button role="combobox" aria-label="Time in force">Good till date</button>
                <button onclick="document.getElementById('reviewprice').textContent=limit.value+'¢';review.hidden=false;this.parentElement.hidden=true">Close All</button>
                </section><section id="review" hidden><h3>Yes · $83,000 or above</h3>
                <div>Contracts 1</div><div>Limit Price <span id="reviewprice"></span></div>
                <div>Time in Force Good till date</div><div>Order summary</div>
                <button onclick="document.body.dataset.submits=Number(document.body.dataset.submits||0)+1;receipt.hidden=false;review.hidden=true">Close</button>
                </section><div id="receipt" hidden><div>Filled quantity 0 of 1</div><button>Done</button></div>''')
            def snapshot(*args): return copy.deepcopy(prediction)
            def record(asset,start,end,update):
                if 'holding_quote' in update:return True
                previous=prediction['purchase'].get('close_order') or {}
                prediction['purchase']['close_order']=dict(previous,**update['close_order'])
                return True
            with patch.object(rh,'read_event_target',return_value=83000):
                self.assertFalse(rh.prepare_close_order(page,'BTC',start,end,snapshot,Mock(),record))
                self.assertNotIn('close_order',prediction['purchase'])
                self.assertIsNone(page.locator('body').get_attribute('data-submits'))
                page.get_by_text('Bid 25¢ · Ask 26¢',exact=True).evaluate("el=>el.textContent='Bid 60¢ · Ask 61¢'")
                self.assertTrue(rh.prepare_close_order(page,'BTC',start,end,snapshot,Mock(),record))
                closing=prediction['purchase']['close_order']
                self.assertEqual(closing['status'],'submitted')
                self.assertEqual(closing['limit_price_cents'],price)
                self.assertEqual(closing['time_in_force'],'good_till_date')
                self.assertTrue(rh.prepare_close_order(page,'BTC',start,end,snapshot,Mock(),record))
                self.assertEqual(page.locator('body').get_attribute('data-submits'),'1')
            browser.close()
