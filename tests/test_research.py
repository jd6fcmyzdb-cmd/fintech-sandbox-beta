from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import json,os,sys,tempfile,unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from accounts import Accounts
from research import Research,parse_dart_rss,download,SourceError

NOW=datetime(2026,12,11,tzinfo=timezone.utc).timestamp()

class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{'DART_API_KEY':'','FRED_API_KEY':'','SEC_USER_AGENT':''});self.env.start();self.addCleanup(self.env.stop)
        self.accounts=Accounts(self.tmp.name)
        self.market=SimpleNamespace(name='fixture market',source='yahoo',quote=Mock(return_value=dict(price='100',timestamp=NOW,received_at=NOW+1,eligible=False)),indicator_snapshot=Mock(return_value=dict(day='2026-12-10')))
        self.research=Research(self.accounts,self.market)

    def test_rss_is_exact_company_match_safe_links_and_real_publication_time(self):
        body='''<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><item><title>삼성전자 공시</title><dc:creator>삼성전자</dc:creator><link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261211000001</link><pubDate>Fri, 11 Dec 2026 01:00:00 GMT</pubDate></item><item><title>가짜</title><dc:creator>삼성전자</dc:creator><link>https://evil.example/?rcpNo=20261211000002</link></item><item><dc:creator>삼성전자 아닌 회사</dc:creator><link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261211000003</link></item></channel></rss>'''.encode()
        rows=parse_dart_rss(body);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['symbol'],'005930');self.assertEqual(rows[0]['published_at'],NOW+3600)
        with self.assertRaises(SourceError):parse_dart_rss(b'<!DOCTYPE rss [<!ENTITY x "boom">]><rss/>')

    def test_upstream_whitelist_rejects_private_http_and_credential_urls(self):
        for url in ['http://dart.fss.or.kr/','https://127.0.0.1/','https://dart.fss.or.kr.evil.example/','https://user:secret@dart.fss.or.kr/']:
            with self.assertRaises(SourceError):download(url)

    def test_slow_stream_has_a_wall_clock_budget(self):
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        with patch('research.build_opener') as opener,patch('research.time.monotonic',side_effect=[0,26]):
            opener.return_value.open.return_value=response
            with self.assertRaises(SourceError):download('https://api.stlouisfed.org/fred/series/observations')
            response.read1.assert_not_called()

    def test_large_identifier_job_does_not_precede_fred_first_observation(self):
        self.research.fred_key='fixture';self.research.dart_key='fixture';self.research.ensure_jobs()
        with closing(self.accounts.connect()) as db,db:db.execute("UPDATE research_jobs SET next_run=? WHERE job NOT IN ('fred:DGS10','dart:codes')",(NOW+1000,))
        with patch.object(self.research,'company_jobs'),patch.object(self.research,'collect',return_value=300) as collect:
            self.research.step(NOW);self.assertEqual(collect.call_args[0][0],'fred:DGS10')

    def test_revisions_keep_previous_values_and_readers_do_not_fetch(self):
        rows=[dict(date='2026-12-10',value='4.5')]
        self.research.store_observations('fred','DGS10',rows,'%',NOW)
        self.research.store_observations('fred','DGS10',rows,'%',NOW+1)
        self.research.store_observations('fred','DGS10',[dict(date='2026-12-10',value='4.6')],'%',NOW+2)
        self.research.store_observations('fred','DGS10',rows,'%',NOW+3)
        with closing(self.accounts.connect()) as db:
            history=[dict(r) for r in db.execute('SELECT * FROM research_observations ORDER BY first_seen')]
        self.assertEqual([r['value'] for r in history],['4.5','4.6','4.5']);self.assertEqual(history[0]['last_seen'],NOW+1)
        self.research.fred_key='not-exposed-test-secret'
        with patch.object(self.research,'collect') as fetch:
            result=self.research.snapshot('005930');fetch.assert_not_called()
        fred=next(r for r in result['macro'] if r['series']=='DGS10' and r['source']=='FRED')
        self.assertEqual(fred['latest']['value'],'4.5');self.assertEqual(fred['latest']['first_seen'],NOW+3)
        self.assertNotIn('not-exposed-test-secret',json.dumps(result));self.assertEqual(result['analysis']['mode'],'observed_facts')

    def test_failures_are_isolated_sanitized_and_do_not_erase_last_success(self):
        with patch.object(self.research,'company_jobs'),patch.object(self.research,'collect',side_effect=OSError('private key secret=EXPOSED')):
            self.research.step(NOW)
        with closing(self.accounts.connect()) as db:job=dict(db.execute('SELECT * FROM research_jobs WHERE last_attempt=?',(NOW,)).fetchone())
        self.assertTrue(job['error']);self.assertNotIn('EXPOSED',job['error']);self.assertEqual(job['lease_until'],0)
        with patch.object(self.research,'company_jobs'),patch.object(self.research,'collect',return_value=300) as collect:
            self.research.step(NOW+16);self.assertEqual(collect.call_count,1)

    def test_multi_instance_lease_and_disabled_mode_do_not_call_upstream(self):
        with closing(self.accounts.connect()) as db,db:db.execute('UPDATE research_jobs SET lease_until=?,next_run=?',(NOW+90,NOW))
        another=Research(self.accounts,self.market)
        with patch.object(another,'company_jobs'),patch.object(another,'collect') as collect:another.step(NOW);collect.assert_not_called()
        another.enabled=False
        with patch.object(another,'collect') as collect:another.step(NOW+100);collect.assert_not_called()

    def test_documents_are_deduplicated_and_future_publications_rejected(self):
        base=dict(id='20261211000001',symbol='005930',title='보고서',url='https://dart.fss.or.kr/api/link.jsp?rcpNo=20261211000001',published_at=NOW-1)
        self.research.store_documents('dart',[base,dict(base,id='future',published_at=NOW+10000)],NOW)
        self.research.store_documents('dart',[base],NOW+1)
        result=self.research.snapshot('005930');self.assertEqual(len(result['documents']),1);self.assertEqual(result['documents'][0]['first_seen'],NOW)
        self.assertEqual(self.research.snapshot('AAPL')['documents'],[])

    def test_fred_parser_ignores_missing_data_without_inventing_release_time(self):
        self.research.fred_key='private-test-key'
        response=dict(observations=[dict(date='2026-12-10',value='.'),dict(date='2026-12-09',value='4.2')])
        with patch('research.download',return_value=json.dumps(response).encode()):self.research.collect('fred:DGS10',NOW)
        row=next(r for r in self.research.snapshot('005930')['macro'] if r['source']=='FRED' and r['series']=='DGS10')['latest']
        self.assertEqual(row['observed_on'],'2026-12-09');self.assertEqual(row['first_seen'],NOW);self.assertNotIn('published_at',row)

    def test_korean_observation_date_and_later_precise_rss_timestamp(self):
        evening=datetime(2026,12,10,23,tzinfo=timezone.utc).timestamp()
        self.research.store_observations('yahoo','^KS11',[dict(date='2026-12-11',value='2500')],'지수',evening)
        row=dict(id='20261210000001',symbol='005930',title='보고서',url='https://dart.fss.or.kr/',published_at=None,published_on='2026-12-10')
        self.research.store_documents('dart',[row],NOW)
        self.research.store_documents('dart',[dict(row,published_at=NOW-100)],NOW+1)
        self.research.store_documents('dart',[row],NOW+2)
        result=self.research.snapshot('005930')
        self.assertEqual(result['documents'][0]['published_at'],NOW-100)
        self.assertEqual(result['documents'][0]['first_seen'],NOW)
        self.assertEqual(next(m for m in result['macro'] if m['series']=='^KS11')['latest']['observed_on'],'2026-12-11')

    def test_rollout_recovers_known_new_jobs_and_ignores_future_job_types(self):
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE research_jobs SET next_run=?',(NOW+1000,))
            db.execute('INSERT INTO research_jobs(job,next_run,error) VALUES(?,?,?)',('financial:005930',NOW+900,'지원하지 않는 수집 작업이에요.'))
        self.research.dart_key='fixture';self.research.ensure_jobs()
        with closing(self.accounts.connect()) as db:self.assertEqual(db.execute('SELECT next_run,error FROM research_jobs WHERE job=?',('financial:005930',)).fetchone()[0],0)
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE research_jobs SET next_run=?',(NOW+1000,))
            db.execute('INSERT INTO research_jobs(job,next_run) VALUES(?,0)',('future_provider:005930',))
        with patch.object(self.research,'company_jobs'),patch.object(self.research,'collect') as collect:self.research.step(NOW);collect.assert_not_called()

    def test_bound_collection_queries_are_valid_postgresql_placeholder_syntax(self):
        import ast
        from psycopg._queries import _query2pg_nocache
        from database import qualified_query
        for filename in ['research.py','research_signals.py','research_forward.py']:
            tree=ast.parse((Path(__file__).resolve().parents[1]/'app'/filename).read_text(encoding='utf8'))
            for call in ast.walk(tree):
                if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Attribute) or call.func.attr not in ('execute','executemany') or len(call.args)<2:continue
                if not isinstance(call.args[0],ast.Constant) or not isinstance(call.args[0].value,str):continue
                statement=qualified_query(call.args[0].value.replace('?','%s'),'fintech_accounts').as_string()
                with self.subTest(filename=filename,query=statement):_query2pg_nocache(statement.encode(),'utf-8')
