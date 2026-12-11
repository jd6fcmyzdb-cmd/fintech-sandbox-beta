from contextlib import closing
from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
import json,os,sys,tempfile,unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from research_sec import CIKS,parse_sec_financials,filing_url,fact_row
from research_signals import analyze,ResearchSignals
from research import Research
from accounts import Accounts
from catalog import CATALOG
from test_research_signals import bars,series,DAY

NOW=datetime(2026,12,11,14,tzinfo=timezone.utc).timestamp()
FIXTURE=json.loads((Path(__file__).parent/'fixtures/sec_companyfacts_sample.json').read_text(encoding='utf8'))


class SecFinancialTests(unittest.TestCase):
    def parsed(self,symbol='MSFT',data=None):
        return parse_sec_financials(data or FIXTURE[symbol]['data'],CIKS[symbol],NOW)

    def test_actual_apple_annual_microsoft_fiscal_quarter_and_nvidia_new_concept(self):
        apple=self.parsed('AAPL');ms=self.parsed();nv=self.parsed('NVDA')
        self.assertEqual(apple['period']['kind'],'annual');self.assertEqual(apple['metrics']['revenue']['current'],'478834000000')
        self.assertEqual(ms['period']['start'],'2026-07-01');self.assertEqual(ms['period']['end'],'2026-09-30')
        self.assertEqual(ms['metrics']['revenue']['current'],'92279000000');self.assertEqual(ms['metrics']['revenue']['previous'],'77673000000')
        self.assertEqual(nv['metrics']['revenue']['concept'],'Revenues');self.assertEqual(nv['period']['kind'],'quarter')
        for result in (apple,ms,nv):
            self.assertEqual(set(result['metrics']),{'revenue','operating_profit'})
            self.assertEqual(result['metrics']['revenue']['receipt'],result['metrics']['operating_profit']['receipt'])

    def test_actual_bank_does_not_substitute_net_profit_for_missing_operating_income(self):
        result=self.parsed('JPM')
        self.assertEqual(set(result['metrics']),{'revenue'})
        self.assertEqual(result['metrics']['revenue']['concept'],'RevenuesNetOfInterestExpense')

    def test_actual_old_tsm_data_is_omitted_and_native_currency_is_not_converted(self):
        self.assertIsNone(self.parsed('TSM'))
        historical=datetime(2025,6,1,tzinfo=timezone.utc).timestamp()
        result=parse_sec_financials(FIXTURE['TSM']['data'],CIKS['TSM'],historical)
        self.assertEqual(result['currency'],'TWD');self.assertEqual(result['metrics']['revenue']['previous'],'2161735800000')
        self.assertEqual(result['period']['kind'],'annual')

    def test_current_and_comparative_must_share_filing_concept_currency_and_duration(self):
        data=deepcopy(FIXTURE['MSFT']['data']);units=data['facts']['us-gaap']['RevenueFromContractWithCustomerExcludingAssessedTax']['units']
        current=self.parsed()['metrics']['revenue'];accn=current['receipt']
        for row in units['USD']:
            if row['accn']==accn and row.get('end')=='2025-09-30':row['accn']='0000789019-25-000001'
        result=self.parsed(data=data);self.assertNotIn('revenue',result['metrics'])
        data=deepcopy(FIXTURE['MSFT']['data'])
        for concept in data['facts']['us-gaap'].values():
            for row in concept['units']['USD']:
                if row['accn']==accn and row.get('end')=='2025-09-30':row['start']='2025-01-01'
        # Earlier, unmodified annual filings can still be used, but never a mixed/YTD quarter.
        result=self.parsed(data=data)
        self.assertTrue(result is None or result['period']['kind']=='annual')

    def test_future_filings_bad_cik_non_monetary_units_and_conflicts_are_rejected(self):
        data=deepcopy(FIXTURE['MSFT']['data']);self.assertIsNone(parse_sec_financials(data,CIKS['AAPL'],NOW))
        for concept in data['facts']['us-gaap'].values():
            for row in concept['units']['USD']:row['filed']='2027-01-01'
        self.assertIsNone(self.parsed(data=data))
        data=deepcopy(FIXTURE['MSFT']['data'])
        for concept in data['facts']['us-gaap'].values():concept['units']={'shares':concept['units']['USD']}
        self.assertIsNone(self.parsed(data=data))
        self.assertIsNone(fact_row(dict(start='2026-01-01',end='2026-09-30',filed='2026-11-01',val=1,form='10-Q',accn='0000789019-26-000001'),datetime(2026,12,11).date()))
        self.assertEqual(filing_url('bad','bad'),'')

    def test_actual_sec_financials_enter_the_same_composite_score_and_source_evidence(self):
        financial=self.parsed();result=analyze('MSFT',bars(),series(),financial,[],NOW,DAY)
        self.assertTrue(result['coverage']['disclosure']);self.assertEqual(result['groups']['disclosure'],2)
        facts=[f for f in result['facts'] if f['group']=='disclosure']
        self.assertEqual(len(facts),2);self.assertTrue(all(f['source'].startswith('SEC EDGAR') for f in facts))
        self.assertTrue(all(f['value']['currency']=='USD' for f in facts));self.assertTrue(all(f['url'].startswith('https://www.sec.gov/Archives/') for f in facts))
        self.assertTrue(all('previous_period' in f['value'] for f in facts))

    def test_public_ciks_cover_all_supported_us_companies(self):
        self.assertEqual(set(CIKS),{s['symbol'] for s in CATALOG if s['region']=='US'})
        self.assertTrue(all(len(cik)==10 and cik.isdigit() for cik in CIKS.values()))


class SecCollectionTests(unittest.TestCase):
    def test_collection_stores_actual_data_marks_analysis_dirty_and_does_not_expose_contact(self):
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'SEC_USER_AGENT':'FintechSandbox admin@example.com','DART_API_KEY':'','FRED_API_KEY':''}):
            accounts=Accounts(directory);research=Research(accounts,SimpleNamespace())
            service=ResearchSignals(research)
            with patch('research.download',return_value=json.dumps(FIXTURE['MSFT']['data']).encode()) as fetch:
                self.assertEqual(research.collect('secfinancial:MSFT',NOW),86400)
            self.assertIn('companyfacts/CIK0000789019.json',fetch.call_args[0][0]);self.assertEqual(fetch.call_args[0][1],'FintechSandbox admin@example.com')
            with closing(accounts.connect()) as db:
                row=db.execute('SELECT body FROM research_financials WHERE symbol=?',('MSFT',)).fetchone()
                self.assertEqual(json.loads(row['body'])['source'],'SEC EDGAR')
                self.assertNotIn('admin@example.com',row['body'])
                self.assertEqual(db.execute('SELECT next_eval FROM research_signal_current WHERE symbol=?',('MSFT',)).fetchone()[0],-1)
            with patch.object(research,'owned_symbols',return_value=['MSFT','TSM','JPM']):research.company_jobs()
            with closing(accounts.connect()) as db:jobs=[r[0] for r in db.execute('SELECT job FROM research_jobs')]
            for s in ['MSFT','TSM','JPM']:self.assertIn('secfinancial:'+s,jobs)
            with closing(accounts.connect()) as db,db:db.execute('UPDATE research_jobs SET next_run=?',(NOW+1000,));db.execute('UPDATE research_jobs SET next_run=0 WHERE job=?',('secfinancial:MSFT',))
            with patch.object(research,'company_jobs'),patch.object(research,'collect',return_value=86400) as collect:research.step(NOW);self.assertEqual(collect.call_args[0][0],'secfinancial:MSFT')
