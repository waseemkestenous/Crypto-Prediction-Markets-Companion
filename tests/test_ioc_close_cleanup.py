import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
import robinhood_target as rh


class IocCloseCleanupTests(unittest.TestCase):
    def test_timeout_releases_only_verified_zero_fill_cancellation(self):
        now = datetime.now().astimezone()
        for age, tif, filled, terminal, allowed in (
                (4, 'ioc', 0, 'Cancelled', False),
                (6, 'good_till_date', 0, 'Cancelled', False),
                (6, 'ioc', 1, 'Cancelled', False),
                (6, 'ioc', 5, 'Filled', False),
                (6, 'ioc', 0, 'Pending', False),
                (6, 'ioc', 0, 'Cancelled', True)):
            with self.subTest(age=age, tif=tif, filled=filled, terminal=terminal):
                page, record = Mock(), Mock(return_value=True)
                page.locator.return_value.inner_text.return_value = (
                    f'{terminal}\nYes · $83000 or above\nFilled quantity {filled} of 5')
                prediction = {'purchase': {'status': 'filled', 'direction': 'UP / ABOVE',
                    'target': 83000, 'contracts': 5, 'close_order': {
                        'status': 'submitted', 'contracts': 5, 'time_in_force': tif,
                        'submitted_at': (now-timedelta(seconds=age)).isoformat()}}}
                with patch.object(rh, 'read_event_target', return_value=83000):
                    self.assertEqual(rh.clear_cancelled_ioc_close(
                        page, 'BTC', now, now, prediction, record, Mock()), allowed)
                self.assertEqual(record.called, allowed)
                self.assertEqual(page.reload.called, allowed)
                if allowed:
                    self.assertEqual(record.call_args.args[3]['close_order']['status'], 'cancelled')

    def test_backend_archives_cancelled_close_and_keeps_holding(self):
        import app
        now = datetime.now().astimezone()
        closing = {'status': 'submitted', 'contracts': 5, 'time_in_force': 'ioc',
                   'attempted_at': now.isoformat(), 'submitted_at': now.isoformat()}
        holding = {'status': 'filled', 'target': 83000, 'contracts': 5, 'close_order': closing}
        update = {'target': 83000, 'close_order': dict(status='cancelled', filled_quantity=0,
            receipt_contracts=5, confirmed_by='visible_cancelled_ioc_receipt',
            expected_attempted_at=now.isoformat(), expected_submitted_at=now.isoformat())}
        with patch.object(app.round_history, 'get', return_value={'purchase': holding}), \
             patch.object(app.round_history, 'upsert') as save:
            self.assertTrue(app._record_robinhood_purchase('BTC', now, now, update))
            result = save.call_args.kwargs['purchase']
            self.assertEqual(result['status'], 'filled')
            self.assertIsNone(result['close_order'])
            self.assertEqual(len(result['cancelled_close_orders']), 1)
            update['close_order']['expected_submitted_at'] = 'stale'
            save.reset_mock()
            self.assertFalse(app._record_robinhood_purchase('BTC', now, now, update))
            save.assert_not_called()

    def test_ioc_timeout_marks_cancelled_without_requiring_cancelled_receipt(self):
        now=datetime.now().astimezone()
        for age,tif,expected in ((4,'ioc',False),(6,'ioc',True),(6,'good_till_date',False)):
            page,record=Mock(),Mock(return_value=True)
            p={'purchase':{'status':'filled','target':83000,'contracts':1,'close_order':{
                'status':'submitted','contracts':1,'time_in_force':tif,
                'submitted_at':(now-timedelta(seconds=age)).isoformat()}}}
            self.assertEqual(rh.timeout_ioc_close(page,'BTC',now,now,p,record,Mock()),expected)
            if expected:
                close=record.call_args.args[3]['close_order']
                self.assertEqual(close['status'],'cancelled')
                self.assertTrue(close['reconcile_pending'])
                self.assertEqual(close['cancellation_scope'],'app_record')
            else:record.assert_not_called()

    def test_timeout_requires_full_matching_position_before_retry(self):
        now=datetime.now().astimezone()
        p={'purchase':{'status':'filled','target':83000,'contracts':5,'direction':'UP / ABOVE',
            'close_order':{'status':'cancelled','contracts':5,'time_in_force':'ioc','reconcile_pending':True}}}
        for quantity,side,expected in ((4,'UP / ABOVE',False),(5,'DOWN / BELOW',False),(5,'UP / ABOVE',True)):
            record=Mock(return_value=True)
            def observe(page,asset,start,end,callback):
                return callback(asset,start,end,{'target':83000,'available_contracts':quantity,'position_direction':side})
            with patch.object(rh,'observe_positions_section',side_effect=observe):
                self.assertTrue(rh.timeout_ioc_close(Mock(),'BTC',now,now,p,record,Mock()))
            self.assertEqual(record.called,expected)

    def test_backend_keeps_timeout_cancelled_close_blocked_until_reconciled(self):
        import app
        now=datetime.now().astimezone();stamp=(now-timedelta(seconds=6)).isoformat()
        closing={'status':'submitted','contracts':1,'time_in_force':'ioc','submitted_at':stamp}
        holding={'status':'filled','target':83000,'contracts':1,'close_order':closing}
        update={'target':83000,'close_order':{'status':'cancelled','reconcile_pending':True,
            'cancellation_reason':'ioc_confirmation_timeout','expected_attempted_at':None,'expected_submitted_at':stamp}}
        with patch.object(app.round_history,'get',return_value={'purchase':holding}), \
             patch.object(app.round_history,'upsert') as save:
            self.assertTrue(app._record_robinhood_purchase('BTC',now,now,update))
            saved=save.call_args.kwargs['purchase']
            self.assertEqual(saved['close_order']['status'],'cancelled')
            self.assertTrue(saved['close_order']['reconcile_pending'])
            self.assertNotIn('cancelled_close_orders',saved)
