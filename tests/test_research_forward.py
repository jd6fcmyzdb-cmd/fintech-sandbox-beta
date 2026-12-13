from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'app'))
from accounts import Accounts
from research import Research
from research_forward import ResearchForward, outcomes, planned_days
from research_signals import classify, VERSION

OBSERVED = datetime(2026, 1, 16, 18, tzinfo=timezone.utc).timestamp()


def fixture(direction='rise'):
    event = dict(symbol='MSFT', direction=direction, observed=OBSERVED)
    days = planned_days('MSFT', OBSERVED)
    bars = [dict(day=d, price=str(100+i), adjusted_close=str(100+i)) for i, d in enumerate(days)]
    return event, days, bars


class ForwardMathTests(unittest.TestCase):
    def test_exchange_dates_skip_weekends_holidays_and_use_local_observation_date(self):
        self.assertEqual(planned_days('MSFT', OBSERVED)[0], '2026-01-20')  # MLK Day.
        stamp = datetime(2026, 1, 2, 1, tzinfo=timezone.utc).timestamp()
        self.assertEqual(planned_days('MSFT', stamp)[0], '2026-01-02')
        self.assertEqual(planned_days('005930', stamp)[0], '2026-01-05')

    def test_next_close_entry_exact_horizons_and_no_future_price_use(self):
        e, days, bars = fixture()
        bars += [dict(day='2026-01-16', price='1', adjusted_close='1')]
        results, progress = outcomes(e, bars, days[5])
        self.assertEqual([r['horizon'] for r in results], [5])
        self.assertEqual(results[0]['entry_adjusted'], 100)
        self.assertAlmostEqual(results[0]['hold_pct'], 5)
        self.assertEqual(results[0]['excess_pp'], 0)
        self.assertEqual(progress['horizons']['20'], 'pending')
        self.assertEqual(results, outcomes(e, bars[:-2]+[dict(bars[-2], adjusted_close='999999')]+bars[-1:], days[5])[0])
        self.assertEqual(len(outcomes(e, bars, days[60])[0]), 3)

    def test_fall_is_cash_not_profitable_short_and_drawdown_includes_peak(self):
        e, days, bars = fixture('fall')
        for bar, value in zip(bars[:6], [100, 120, 90, 100, 95, 80]):
            bar['adjusted_close'] = str(value)
        result = outcomes(e, bars, days[5])[0][0]
        self.assertAlmostEqual(result['hold_pct'], -20)
        self.assertEqual(result['action_pct'], 0)
        self.assertAlmostEqual(result['excess_pp'], 20)
        self.assertAlmostEqual(result['hold_drawdown_pct'], -100/3)
        self.assertEqual(result['action_drawdown_pct'], 0)
        self.assertAlmostEqual(result['adverse_pct'], -20)
        self.assertTrue(result['direction_correct'])

    def test_missing_invalid_or_conflicting_adjusted_prices_never_fall_back_to_raw(self):
        e, days, bars = fixture()
        for broken in [bars[:2]+bars[3:], [dict(b, adjusted_close=None) for b in bars],
                       bars+[dict(bars[2], adjusted_close='nan')], bars+[dict(bars[2], adjusted_close='999')]]:
            results, progress = outcomes(e, broken, days[60])
            self.assertEqual(results, [])
            self.assertEqual(progress['status'], 'missing_adjusted_data')
        # A raw split-like price jump must not distort adjusted-price evaluation.
        for b in bars[1:]:
            b['price'] = '1'
        self.assertAlmostEqual(outcomes(e, bars, days[5])[0][0]['hold_pct'], 5)


class ForwardPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'DART_API_KEY':'', 'FRED_API_KEY':'', 'SEC_USER_AGENT':''})
        env.start(); self.addCleanup(env.stop)
        self.accounts = Accounts(self.tmp.name)
        self.research = Research(self.accounts, SimpleNamespace(daily_history=lambda s: []))
        self.tracker = ResearchForward(self.research, VERSION, (classify,))

    def record(self, direction, now=OBSERVED):
        result = dict(state=direction, version=VERSION, score=5, generated_at=now)
        with closing(self.accounts.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.tracker.record(db, 'MSFT', 7, result, {'facts':['original']}, now)

    def test_no_backfill_deduplicate_direction_day_and_recover_restart(self):
        self.assertEqual(self.tracker.snapshot('MSFT')['total'], 0)
        self.record('rise'); self.record('rise', OBSERVED+10)
        self.record('mixed', OBSERVED+20); self.record('rise', OBSERVED+30)
        self.record('fall', OBSERVED+40); self.record('fall', OBSERVED-100)
        self.assertEqual(self.tracker.snapshot('MSFT')['total'], 2)
        self.tracker = ResearchForward(self.research, VERSION, (classify,))
        self.assertEqual(self.tracker.snapshot('MSFT')['total'], 2)
        self.record('rise', OBSERVED+86400)
        self.assertEqual(self.tracker.snapshot('MSFT')['total'], 3)

    def test_frozen_evidence_outcomes_and_model_cohorts(self):
        self.record('rise')
        e, days, bars = fixture()
        self.tracker.review('MSFT', bars, days[5], OBSERVED+2000000)
        before = self.tracker.snapshot('MSFT')
        self.assertEqual(before['summaries'][0]['matured'], 1)
        self.assertEqual(before['summaries'][0]['pending'], 0)
        self.assertIsNone(before['summaries'][2]['mean_hold_pct'])
        self.assertAlmostEqual(before['events'][0]['outcomes'][0]['hold_pct'], 5)
        bars[5]['adjusted_close'] = '900'
        self.tracker.review('MSFT', bars, days[60], OBSERVED+9000000)
        after = self.tracker.snapshot('MSFT')
        self.assertAlmostEqual(next(r for r in after['events'][0]['outcomes'] if r['horizon']==5)['hold_pct'], 5)
        with closing(self.accounts.connect()) as db:
            saved = db.execute('SELECT body,evidence FROM research_forward_signals').fetchone()
            self.assertEqual(json.loads(saved['evidence']), {'facts':['original']})
            self.assertEqual(json.loads(saved['body'])['generated_at'], OBSERVED)
        changed = ResearchForward(self.research, VERSION+'-different', (classify,))
        self.assertEqual(changed.snapshot('MSFT')['total'], 0)
        self.assertEqual(self.tracker.snapshot('MSFT')['total'], 1)

    def test_review_worker_uses_completed_day_and_persistent_lease(self):
        self.record('rise')
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE research_forward_state SET lease_until=?', (OBSERVED+100,))
        with patch.object(self.tracker, 'review') as review:
            self.tracker.step(OBSERVED); review.assert_not_called()
        e, days, bars = fixture()
        self.research.market.daily_history = lambda s: bars
        info = dict(previous_close_at=datetime.fromisoformat(days[5]+'T21:00:00+00:00').timestamp(), timezone='America/New_York')
        with patch('research_forward.schedule', return_value=info):
            self.tracker.step(OBSERVED+2000000)
        self.assertEqual(len(self.tracker.snapshot('MSFT')['events'][0]['outcomes']), 1)


if __name__ == '__main__':
    unittest.main()
