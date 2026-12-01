import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import app
import robinhood_target as rh


class PendingTargetFallbackTests(unittest.TestCase):
    def setUp(self):
        patcher=patch.dict(app.ORDER_SETTINGS, use_previous_round_target=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_disabled_fallback_never_reads_prices(self):
        with patch.dict(app.ORDER_SETTINGS, use_previous_round_target=False), patch.object(app.price_history,'load') as load:
            self.assertIsNone(app.previous_round_last_price('BTC',None,None))
            load.assert_not_called()

    def test_setting_requires_boolean_and_round_trips(self):
        import order_settings
        self.assertTrue(order_settings.validate(dict(order_settings.DEFAULTS,use_previous_round_target=True))['use_previous_round_target'])
        for value in (1, 'true', None):
            with self.assertRaises(ValueError):
                order_settings.validate(dict(order_settings.DEFAULTS,use_previous_round_target=value))

    def test_pending_target_retains_round_validation_and_prices(self):
        start=datetime(2026,11,19,11,tzinfo=timezone.utc)
        end=start+timedelta(minutes=15)
        title='BTC 15 min · 6:00–6:15 AM EST'
        body='$TBD or above\n6.0¢\nEvent day November 19, 2026'
        self.assertTrue(rh.target_is_pending(body))
        with self.assertRaises(rh.PendingTargetError):rh.parse_event(title,body,'BTC',start,end)
        substituted=rh.pending_target_text(body,63500.12)
        self.assertEqual(rh.parse_event(title,substituted,'BTC',start,end),63500.12)
        self.assertEqual(rh.parse_contract_prices(substituted,63500.12)['yes_cents'],6)
        with self.assertRaises(ValueError):
            rh.parse_event(title,substituted,'BTC',start+timedelta(minutes=15),end+timedelta(minutes=15))

    def test_official_about_target_wins_over_provisional_and_tbd_header(self):
        start=datetime(2026,11,19,11,tzinfo=timezone.utc)
        end=start+timedelta(minutes=15)
        title='BTC 15 min · 6:00–6:15 AM EST'
        body='$TBD or above\n6.0¢\nAbout $63,686.35 target price Event day November 19, 2026'
        self.assertEqual(rh.parse_event(title,body,'BTC',start,end),63686.35)
        text=rh.pending_target_text(body,63700.09)
        self.assertEqual(rh.parse_event(title,text,'BTC',start,end),63686.35)
        self.assertEqual(rh.parse_contract_prices(text,63686.35)['yes_cents'],6)

    def test_previous_round_last_tick_must_be_close_to_boundary(self):
        start=datetime(2026,11,19,11,tzinfo=timezone.utc);end=start+timedelta(minutes=15)
        for age,expected in ((1,63500.12),(10,63500.12),(11,None),(0,None)):
            with patch.object(app.price_history,'load',return_value=[{'price':63500.12,'observed_at':(start-timedelta(seconds=age)).isoformat()}]):
                self.assertEqual(app.previous_round_last_price('BTC',start,end),expected)
        with patch.object(app.price_history,'load',return_value=[]):
            self.assertIsNone(app.previous_round_last_price('BTC',start,end))
