from contextlib import closing
from copy import deepcopy
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import json,os,sys,tempfile,unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from accounts import Accounts
from research import Research
from research_financials import reporting_period,parse_financials
from research_signals import ResearchSignals,analyze,classify,VERSION
from push import Push
from server import App

NOW=datetime(2026,12,11,13,tzinfo=timezone.utc).timestamp()
DAY='2026-12-11'


def bars(direction=1):
    return [dict(day=(date(2026,9,3)+timedelta(days=i)).isoformat(),price=str(200+direction*i),high=str(202+direction*i),low=str(198+direction*i),volume='1000') for i in range(100)]


def series(direction=1):
    result={}
    for source,key,values,days in [
        ('yahoo','^KS11',[200+direction*i for i in range(30)],[(date(2026,12,11)-timedelta(days=29-i)).isoformat() for i in range(30)]),
        ('yahoo','^GSPC',[200+direction*i for i in range(30)],[(date(2026,12,11)-timedelta(days=29-i)).isoformat() for i in range(30)]),
        ('yahoo','^VIX',[18 if direction==1 else 30],['2026-12-11']),
        ('fred','DGS10',[4]*22,[(date(2026,12,9)-timedelta(days=21-i)).isoformat() for i in range(22)]),
        ('fred','UNRATE',[4]*4,['2026-08-01','2026-09-01','2026-10-01','2026-11-01'])]:
        result[source+':'+key]=[dict(observed_on=day,value=str(v),first_seen=NOW-10,last_seen=NOW-1) for v,day in zip(values,days)]
    return result


class SignalMathTests(unittest.TestCase):
    def test_rise_fall_mixed_gates_and_missing_disclosure_are_explicit(self):
        for sign,state in [(1,'rise'),(-1,'fall')]:
            report=analyze('005930',bars(sign),series(sign),None,[],NOW,DAY)
            self.assertEqual(report['state'],state);self.assertFalse(report['coverage']['disclosure'])
            self.assertIsNone(report['groups']['disclosure']);self.assertTrue(report['warnings'])
            self.assertEqual(report['score'],sum(f['score'] for f in report['facts']))
        self.assertEqual(classify(7,2,True),'mixed');self.assertEqual(classify(-7,-2,True),'mixed')
        self.assertEqual(classify(14,7,False),'hold')

    def test_missing_old_data_future_observations_and_incomplete_bars_hold(self):
        data=series();data.pop('fred:UNRATE')
        self.assertEqual(analyze('005930',bars(),data,None,[],NOW,DAY)['state'],'hold')
        data=series()
        for row in data['yahoo:^VIX']:row['last_seen']=NOW-3*86400
        self.assertEqual(analyze('005930',bars(),data,None,[],NOW,DAY)['state'],'hold')
        data=series();data['yahoo:^VIX'][0]['first_seen']=NOW+100
        self.assertEqual(analyze('005930',bars(),data,None,[],NOW,DAY)['state'],'hold')
        self.assertEqual(analyze('005930',bars()[:-1],series(),None,[],NOW,DAY)['state'],'hold')
        self.assertEqual(analyze('005930',bars()[-20:],series(),None,[],NOW,DAY)['state'],'hold')

    def test_future_bar_does_not_change_result_or_explanation(self):
        base=analyze('005930',bars(),series(),None,[],NOW,DAY)
        more=analyze('005930',bars()+[dict(day='2026-12-12',price='0',high='1',low='0')],series(),None,[],NOW,DAY)
        self.assertEqual(base,more)

    def test_revisions_use_latest_available_value_not_future_version(self):
        data=series();data['yahoo:^VIX'] += [dict(observed_on=DAY,value='35',first_seen=NOW-2,last_seen=NOW-1),dict(observed_on=DAY,value='1',first_seen=NOW+1,last_seen=NOW+1)]
        report=analyze('005930',bars(),data,None,[],NOW,DAY)
        self.assertEqual(next(f for f in report['facts'] if f['key']=='vix')['value']['value'],35)

    def test_titles_are_never_sentiment_scores_and_financials_compare_same_period(self):
        period=reporting_period(date(2026,12,11));self.assertEqual(period['code'],'11014')
        row=dict(sj_div='IS',bsns_year='2026',reprt_code='11014',account_id='ifrs-full_Revenue',account_nm='매출액',thstrm_amount='110',frmtrm_amount='999',frmtrm_q_amount='100',currency='KRW',rcept_no='20261111000001')
        financial=parse_financials([row],period,'CFS',NOW-1)
        self.assertEqual(financial['metrics']['revenue']['previous'],'100')
        report=analyze('005930',bars(),series(),financial,[dict(title='대박 상승 호재',url='https://dart.fss.or.kr/')],NOW,DAY)
        self.assertEqual(report['groups']['disclosure'],1)
        self.assertFalse(any(f['value']== '대박 상승 호재' for f in report['facts']))
        missing=parse_financials([dict(row,frmtrm_q_amount='')],period,'CFS',NOW)
        self.assertIsNone(missing)
        self.assertIsNone(parse_financials([dict(row,currency='USD')],period,'CFS',NOW))
        self.assertIsNone(parse_financials([row,dict(row,thstrm_amount='120')],period,'CFS',NOW))

    def test_annual_uses_prior_year_and_negative_profit_is_not_growth_percentage(self):
        p=reporting_period(date(2026,4,2));self.assertEqual(p['code'],'11011');self.assertEqual(p['year'],'2025')
        row=dict(sj_div='IS',bsns_year='2025',reprt_code='11011',account_nm='영업이익',thstrm_amount='(20)',frmtrm_amount='100',currency='KRW',rcept_no='20260330000001')
        f=parse_financials([row],p,'OFS',NOW-1)
        # Old annual data is omitted instead of overriding a current price trend.
        self.assertFalse(analyze('005930',bars(),series(),f,[],NOW,DAY)['coverage']['disclosure'])


class SignalPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{'DART_API_KEY':'','FRED_API_KEY':'','SEC_USER_AGENT':'','VAPID_PRIVATE_KEY':''});self.env.start();self.addCleanup(self.env.stop)
        self.accounts=Accounts(self.tmp.name);self.push=Push(self.accounts)
        self.research=Research(self.accounts,SimpleNamespace(daily_history=lambda symbol:bars()))
        self.service=ResearchSignals(self.research,self.push)
        self.symbol='005930'
        for key,rows in series().items():
            source,name=key.split(':',1)
            for r in rows:self.research.store_observations(source,name,[dict(date=r['observed_on'],value=r['value'])],'%',NOW-1)

    def test_reports_are_immutable_deduplicated_and_stale_cache_becomes_hold(self):
        info=dict(previous_close_at=NOW-1,timezone='Asia/Seoul')
        with patch('research_signals.schedule',return_value=info):
            first,a=self.service.evaluate(self.symbol,NOW);second,b=self.service.evaluate(self.symbol,NOW+1)
        self.assertEqual(first,second)
        with closing(self.accounts.connect()) as db:
            row=db.execute('SELECT * FROM research_reports WHERE id=?',(first,)).fetchone()
            self.assertEqual(json.loads(row['body'])['version'],VERSION)
            self.assertEqual(len(json.loads(row['evidence'])['bars']),100)
        with patch('research_signals.time.time',return_value=NOW+2000):self.assertEqual(self.service.snapshot(self.symbol)['state'],'hold')

    def test_preferences_are_account_scoped_and_non_bool_rejected(self):
        _,token=self.accounts.authenticate('alice','test-password-2026',True);uid=self.accounts.session(token)['id']
        self.assertFalse(self.service.preference(uid)['enabled'])
        self.service.preference(uid,True);self.assertTrue(self.service.preference(uid)['enabled']);self.assertFalse(self.service.preference(uid+1)['enabled'])
        with self.assertRaises(ValueError):self.service.preference(uid,1)

    def test_change_requires_confirmation_is_deduplicated_and_disabled_stops_it(self):
        _,token=self.accounts.authenticate('alice','test-password-2026',True);user=dict(self.accounts.session(token));uid=user['id']
        app=App(self.accounts.directory/f'portfolio-{uid}.sqlite3');app.save_symbols([dict(symbol=self.symbol)])
        self.service.push=SimpleNamespace(enabled=True,queue=Mock(return_value=1))
        with patch('research_signals.time.time',return_value=NOW-1):self.service.preference(uid,True)
        report=analyze(self.symbol,bars(),series(),None,[],NOW,DAY)
        self.service.notify(self.symbol,1,dict(report,state='mixed'),NOW)
        self.service.notify(self.symbol,2,report,NOW+600);self.service.push.queue.assert_not_called()
        self.service.notify(self.symbol,2,report,NOW+1199);self.service.push.queue.assert_not_called()
        self.service.notify(self.symbol,2,report,NOW+1200);self.service.push.queue.assert_called_once()
        self.service.notify(self.symbol,2,report,NOW+1800);self.assertEqual(self.service.push.queue.call_count,1)
        self.service.preference(uid,False);self.service.notify(self.symbol,3,dict(report,state='fall'),NOW+100000)
        self.assertEqual(self.service.push.queue.call_count,1)

    def test_persistent_lease_prevents_double_evaluation(self):
        with closing(self.accounts.connect()) as db,db:db.execute('UPDATE research_signal_current SET lease_until=?',(NOW+90,))
        with patch.object(self.service,'evaluate') as evaluate:self.service.step(NOW);evaluate.assert_not_called()

    def test_new_financials_prioritize_reanalysis_and_recover_across_restart(self):
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE research_signal_current SET next_eval=?,evaluated_at=?',(NOW+600,NOW-10))
            db.execute('INSERT INTO research_financials(symbol,body,collected_at) VALUES(?,?,?)',(self.symbol,'{}',NOW))
        self.service.financial_updated(self.symbol,NOW)
        with closing(self.accounts.connect()) as db:self.assertEqual(db.execute('SELECT next_eval FROM research_signal_current WHERE symbol=?',(self.symbol,)).fetchone()[0],-1)
        with closing(self.accounts.connect()) as db,db:db.execute('UPDATE research_signal_current SET next_eval=?',(NOW+600,))
        ResearchSignals(self.research,self.push)
        with closing(self.accounts.connect()) as db:self.assertEqual(db.execute('SELECT next_eval FROM research_signal_current WHERE symbol=?',(self.symbol,)).fetchone()[0],-1)
