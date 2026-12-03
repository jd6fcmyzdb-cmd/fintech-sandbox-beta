from pathlib import Path
import json
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from rule_status import rule_status


class RuleStatusTests(unittest.TestCase):
    def setUp(self):
        self.rule=dict(id=1,kind='above',enabled=1,mode='market',last_quote=100,config=None)
        self.market=dict(price='100',received_at=110,next_quote=200,next_history=300,
                         quote=dict(eligible=True,market=dict(state='open')))

    def status(self,**kw):
        return rule_status(self.rule,self.market,kw.pop('workers',{}),**kw)

    def test_fulfilled_stopped_and_test_are_not_reported_as_watching(self):
        self.assertEqual(self.status(fulfilled=True)['state'],'fulfilled')
        self.rule['enabled']=0;self.assertEqual(self.status()['state'],'stopped')
        self.rule.update(enabled=1,mode='test');self.assertEqual(self.status()['state'],'test')

    def test_worker_failure_missing_stale_closed_and_first_evaluation(self):
        self.assertEqual(self.status(workers={'market':dict(healthy=False)})['state'],'waiting')
        self.assertEqual(self.status()['state'],'watching')
        self.rule['last_quote']=0;self.assertEqual(self.status()['label'],'첫 판정 대기')
        self.market['quote']['eligible']=False;self.assertEqual(self.status()['label'],'새 시세 대기')
        self.market['quote']['market']['state']='closed';self.assertEqual(self.status()['state'],'closed')
        self.market['error']='private provider error';self.assertEqual(self.status()['label'],'시세 대기')
        self.assertNotIn('private',json.dumps(self.status()))

    def test_only_required_indicators_block_and_stale_daily_data_waits(self):
        self.rule.update(kind='indicators',config=dict(conditions=[dict(metric='rsi')]))
        self.market['indicator_snapshot']=json.dumps(dict(day='2026-12-02',rsi=30,drawdown=None,received_at=100))
        self.assertEqual(self.status()['state'],'scheduled')
        self.rule['config']['conditions'].append(dict(metric='drawdown'))
        self.assertEqual(self.status()['label'],'데이터 대기')
        self.rule['config']['conditions'].pop()
        close=1796279400  # Dec 3 KST regular close
        self.market['quote']['market'].update(closes_at=close,timezone='Asia/Seoul')
        self.assertEqual(self.status(now=close+2800)['label'],'최신 일봉 대기')
        self.assertEqual(self.status(now=close+2800)['evaluated_as_of'],100)


if __name__=='__main__':unittest.main()
