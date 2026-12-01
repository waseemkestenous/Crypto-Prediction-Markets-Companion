import copy
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
from playwright.sync_api import sync_playwright
import robinhood_target as rh


class HistoryCloseTests(unittest.TestCase):
    def test_matches_filled_sell_after_current_buy_and_uses_actual_price(self):
        now=datetime.now().astimezone().replace(second=0,microsecond=0)
        start=now-timedelta(minutes=8);end=start+timedelta(minutes=15)
        bought=start+timedelta(minutes=1);sold=start+timedelta(minutes=4)
        purchase=dict(status='filled',target=83000,contracts=1,direction='UP / ABOVE',attempted_at=bought.isoformat())
        with sync_playwright() as pw:
            b=pw.chromium.launch(channel='chrome',headless=True);page=b.new_page()
            for side,qty,stamp,status,expected in (
                ('Yes',1,sold,'Filled',True),('No',1,sold,'Filled',False),
                ('Yes',2,sold,'Filled',False),('Yes',1,bought-timedelta(minutes=1),'Filled',False),
                ('Yes',1,sold,'Pending',False)):
                fields={'Order status':status,'Filled quantity':f'{qty} of {qty}',
                        'Avg filled price':'$0.61','Commission and fees':'$0.02',
                        'Filled':stamp.strftime('%b %d, %Y at %I:%M %p')}
                cells=''.join(f'<div data-testid="cell-label">{k} {v}</div>' for k,v in fields.items())
                page.set_content(f'<div data-testid="activity-item"><button>$83,000 or above Limit Sell {side}</button><div data-testid="rh-ExpandableItem-content">{cells}</div></div>')
                record=Mock(return_value=True)
                with patch.object(rh,'read_event_target',return_value=83000):
                    self.assertEqual(rh.observe_history_close(page,'BTC',start,end,{'purchase':purchase},record,Mock()),expected)
                self.assertEqual(record.called,expected)
                if expected:self.assertEqual(record.call_args.args[3]['history_close']['execution_price_cents'],61)
            b.close()
