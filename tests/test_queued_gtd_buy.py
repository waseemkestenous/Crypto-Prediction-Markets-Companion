import copy
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
from playwright.sync_api import sync_playwright
import order_settings as settings
import robinhood_target as rh


class QueuedGtdBuyTests(unittest.TestCase):
    def test_limit_respects_strict_bounds_and_modes(self):
        rule=dict(queue_gtd_buy=True,min_price_cents=55,max_price_cents=65)
        self.assertEqual(rh.queued_gtd_limit({'time_in_force':'good_till_date'},rule),64)
        self.assertIsNone(rh.queued_gtd_limit({'time_in_force':'ioc'},rule))
        rule['max_price_cents']=55.05
        self.assertIsNone(rh.queued_gtd_limit({'time_in_force':'good_till_date'},rule))
        for fields in ({'queue_gtd_buy':1},{'time_in_force':'bad'}, {'queue_gtd_buy':True,'entry_mode':'price'}):
            with self.assertRaises(ValueError):settings.validate_fallback(fields)

    def test_rejected_order_is_not_marked_submitted(self):
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        page=Mock()
        page.get_by_role.return_value.first.wait_for.side_effect=PlaywrightTimeoutError('No receipt')
        page.get_by_role.return_value.all.return_value=[]
        page.locator.return_value.inner_text.return_value='Order rejected: invalid limit price'
        page._robinhood_order_error='Robinhood HTTP 400: invalid limit price'
        record=Mock(return_value=True)
        now=datetime.now().astimezone()
        with patch.object(rh,'read_event_target',return_value=83000):
            self.assertFalse(rh.confirm_queued_buy_acceptance(page,'BTC',now,now,
                {'direction':'UP / ABOVE','target':83000,'contracts':5},record,Mock()))
        update=record.call_args.args[-1]
        self.assertNotIn('status',update)
        self.assertIn('400',update['submission_error'])
        self.assertIsNone(update['submission_confirmed_by'])

    def test_pending_gtd_attempt_is_not_erased_by_confirmation_timeout(self):
        now=datetime.now().astimezone()
        prediction={'purchase':{'status':'attempted','attempted_at':(now-timedelta(minutes=1)).isoformat(),
            'conditions':{'time_in_force':'good_till_date'}}}
        record=Mock()
        self.assertFalse(rh.expire_unconfirmed_attempt(Mock(),'BTC',now,now,lambda *args:prediction,record,Mock()))
        record.assert_not_called()

    def test_out_of_range_market_places_verified_gtd_cap_and_keeps_pending(self):
        now=datetime.now().astimezone();start=now-timedelta(minutes=13,seconds=10);end=start+timedelta(minutes=15)
        rule=dict(settings.FALLBACK_DEFAULTS,enabled=True,minute_from=13,minute_to=15,
            min_distance_dollars=None,min_price_cents=55,max_price_cents=65,contracts=5,
            contract_trend_changes=0,min_live_strength='WEAK',queue_gtd_buy=True,time_in_force='good_till_date')
        config=settings.validate(dict(settings.DEFAULTS,time_in_force='ioc',fallbacks=[rule]))
        prediction={'target':83000,'direction':'UP / ABOVE','brti_price':83100,'live_direction':'UP / ABOVE',
            'live_snapshot':{'direction':'UP / ABOVE','confidence':.7},'contract_prices':{'yes_cents':80,'no_cents':21},
            'order_settings':config}
        with sync_playwright() as pw:
            b=pw.chromium.launch(channel='chrome',headless=True);page=b.new_page()
            page.set_content('''<button>Buy Yes</button><button>Buy No</button>
                <button role="combobox" aria-label="Buy In">Contracts</button>
                <label for="qty">Contracts</label><input id="qty" value="0">
                <label for="limit">Limit Price</label><input id="limit" value="80">
                <button role="combobox" aria-label="Time in force" id="tif" onclick="gtd.hidden=false">Immediate or cancel (IOC)</button>
                <button role="option" id="gtd" hidden onclick="tif.textContent='Good till date';gtd.hidden=true">Good till date</button>
                <button onclick="reviewprice.textContent=limit.value+'¢';review.hidden=false">Review order</button>
                <section id="review" hidden><h3>Yes · $83,000 or above</h3><div>Order summary</div>
                <div>Contracts 5</div><div>Limit Price <span id="reviewprice"></span></div><div>Time in Force Good till date</div>
                <button onclick="document.body.dataset.buys=Number(document.body.dataset.buys||0)+1;receipt.hidden=false;review.hidden=true">Buy</button></section>
                <div id="receipt" hidden>Order placed<div>Yes · $83,000 or above</div>Filled quantity 0 of 5 <button>Done</button></div>''')
            updates=[]
            def record(asset,start,end,update):
                updates.append(update)
                prediction['purchase_exists']=True
                return True
            with patch.object(rh,'read_event_target',return_value=83000):
                self.assertTrue(rh.prepare_contract_form(page,'BTC',start,end,lambda *args:copy.deepcopy(prediction),Mock(),record,fallback=True))
                self.assertEqual(updates[0]['limit_price_cents'],64)
                self.assertEqual(updates[0]['conditions']['time_in_force'],'good_till_date')
                self.assertEqual(updates[-1]['status'],'submitted')
                self.assertFalse(any(u.get('status')=='filled' for u in updates))
                self.assertFalse(rh.prepare_contract_form(page,'BTC',start,end,lambda *args:copy.deepcopy(prediction),Mock(),record,fallback=True))
                self.assertEqual(page.locator('body').get_attribute('data-buys'),'1')
            b.close()
