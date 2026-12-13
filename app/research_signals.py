"""Versioned, explainable research signals. No orders or edits to user trading rules."""
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
from math import isfinite
from zoneinfo import ZoneInfo
import json
import threading
import time

from catalog import CATALOG, BY_SYMBOL, supported_symbol
from market_schedule import schedule
from signals import _rsi, _dmi
from research_sec import filing_url, CURRENCIES
from research_forward import ResearchForward

VERSION='evidence-score-v2-sec'
LABELS={'rise':'상승 우세','fall':'하락 우세','mixed':'혼조·관망','hold':'판단 보류'}
METHOD='검증 전 가설 모델 · 점수는 상승 확률이나 매수·매도 지시가 아니에요.'


def finite(value):
    try:n=float(value)
    except (ValueError,TypeError,OverflowError):return None
    return n if isfinite(n) else None


def classify(score,technical,ready):
    if not ready:return 'hold'
    if score>=5 and technical>=3:return 'rise'
    if score<=-5 and technical<=-3:return 'fall'
    return 'mixed'


def analyze(symbol,bars,series,financial,documents,now,expected_day):
    """Pure as-of evaluation; every contribution carries its inputs and exact rule."""
    region=BY_SYMBOL[symbol]['region'];today=datetime.fromtimestamp(now,timezone.utc).date()
    facts=[];warnings=[];blocks=[]
    price_url='https://finance.yahoo.com/quote/'+BY_SYMBOL[symbol]['ticker']+'/'
    def fact(key,group,title,value,score,rule,source,day,url,status='used'):
        facts.append(dict(key=key,group=group,title=title,value=value,score=score,rule=rule,source=source,date=day,url=url,status=status))
    clean=[]
    for bar in bars:
        if bar.get('day','')>expected_day:continue
        p=finite(bar.get('price'))
        if p is None or p<=0 or (clean and bar['day']<=clean[-1]['day']):
            blocks.append('종가 자료에 누락·중복·잘못된 값이 있어요.');clean=[];break
        clean.append(bar)
    technical=0
    if len(clean)<60 or clean[-1]['day']<expected_day:
        blocks.append('최근 완료 거래일까지의 일봉 60개 이상이 필요해요.')
    else:
        prices=[float(b['price']) for b in clean];day=clean[-1]['day']
        ma20=sum(prices[-20:])/20;ma60=sum(prices[-60:])/60
        for key,title,a,b,weight in [('price_ma','종가와 60일 평균',prices[-1],ma60,2),('ma_cross','20일·60일 평균',ma20,ma60,2)]:
            s=weight if a>b*1.005 else -weight if a<b*.995 else 0;technical+=s
            fact(key,'technical',title,dict(current=round(a,4),reference=round(b,4)),s,'위 +2 / 아래 −2 · ±0.5% 안은 0점','Yahoo Finance · 완료 일봉',day,price_url)
        ret=(prices[-1]/prices[-21]-1)*100;s=1 if ret>=3 else -1 if ret<=-3 else 0;technical+=s
        fact('momentum','technical','20거래일 가격 변화',dict(pct=round(ret,3)),s,'+3% 이상 +1 / −3% 이하 −1','Yahoo Finance · 완료 일봉',day,price_url)
        rsi=_rsi(prices);s=1 if rsi>=55 else -1 if rsi<=45 else 0;technical+=s
        fact('rsi','technical','RSI(14) 방향',dict(rsi=round(rsi,2)),s,'55 이상 +1 / 45 이하 −1 · 과매수·과매도 자체가 반전 보장은 아님','Yahoo Finance · 완료 일봉',day,price_url)
        if rsi>=75 or rsi<=25:warnings.append('RSI가 극단 구간이에요. 추세 지속과 급반전 위험이 함께 있어요.')
        dmi=_dmi(clean)[-1]
        s=0 if not dmi or dmi['adx']<25 else 1 if dmi['plus_di']>dmi['minus_di'] else -1 if dmi['minus_di']>dmi['plus_di'] else 0;technical+=s
        fact('dmi','technical','ADX(14)·DI 추세 확인',{k:round(v,2) for k,v in dmi.items()} if dmi else {},s,'ADX ≥25일 때 +DI 우세 +1 / −DI 우세 −1','Yahoo Finance · 완료 일봉',day,price_url,'used' if dmi else 'missing')
        if not dmi:warnings.append('고가·저가가 부족해 ADX는 점수에서 제외했어요.')
    # Revisions use the latest version actually seen by this evaluation time.
    def observations(source,key,max_age):
        rows=series.get(source+':'+key,[]);by_day={}
        for row in sorted(rows,key=lambda r:r['first_seen'],reverse=True):
            zone=ZoneInfo('Asia/Seoul') if key=='^KS11' else timezone.utc
            localday=datetime.fromtimestamp(now,zone).date().isoformat()
            if row['first_seen']<=now and row['last_seen']<=now+60 and row['observed_on']<=localday and finite(row['value']) is not None:by_day.setdefault(row['observed_on'],row)
        values=sorted(by_day.values(),key=lambda r:r['observed_on'])
        if not values or now-values[-1]['last_seen']>2*86400 or (today-date.fromisoformat(values[-1]['observed_on'])).days>max_age:return []
        return values
    market=0;market_ready=True
    index='^KS11' if region=='KR' else '^GSPC';rows=observations('yahoo',index,7)
    if len(rows)<21:
        blocks.append('해당 시장 지수의 최근 일별 관측 21개가 필요해요.');market_ready=False
    else:
        last=rows[-1];v=float(last['value']);avg=sum(float(r['value']) for r in rows[-20:])/20
        change=(v/float(rows[-21]['value'])-1)*100 if float(rows[-21]['value'])>0 else 0
        s=2 if v>avg and change>=2 else -2 if v<avg and change<=-2 else 0;market+=s
        fact('index','market','코스피 흐름' if region=='KR' else 'S&P 500 흐름',dict(value=v,ma20=round(avg,3),change20_pct=round(change,3)),s,'20일 평균 위·20관측 변화 ≥+2%: +2 / 평균 아래·≤−2%: −2','Yahoo Finance',last['observed_on'],'https://finance.yahoo.com/quote/'+index+'/')
    rows=observations('yahoo','^VIX',7)
    if not rows:blocks.append('최근 VIX 관측이 필요해요.');market_ready=False
    else:
        last=rows[-1];v=float(last['value']);s=-1 if v>=25 else 1 if v<=20 else 0;market+=s
        fact('vix','market','시장 예상 변동성 (VIX)',dict(value=v),s,'20 이하 +1 / 25 이상 −1 · 미국 옵션 기준, 국내 시장에는 간접 맥락','Yahoo Finance',last['observed_on'],'https://finance.yahoo.com/quote/^VIX/')
    macro=0;economic_count=0
    rows=observations('fred','DGS10',10)
    if len(rows)>=21:
        a,b=rows[-1],rows[-21];delta=float(a['value'])-float(b['value']);s=-1 if delta>=.25 else 0
        macro+=s;economic_count+=1
        fact('rates','macro','미국 10년 금리 변화',dict(value=float(a['value']),reference=float(b['value']),change_pp=round(delta,3),reference_date=b['observed_on']),s,'21관측 전보다 +0.25%p 이상: −1 / 금리 하락은 경기 악화일 수도 있어 가점 없음','FRED · DGS10',a['observed_on'],'https://fred.stlouisfed.org/series/DGS10')
    rows=observations('fred','CPIAUCSL',70)
    if len(rows)>=14:
        by_date={r['observed_on']:r for r in rows};a=rows[-1];d=date.fromisoformat(a['observed_on']);prior=date(d.year-1,d.month,1).isoformat()
        prevmonth=date(d.year if d.month>1 else d.year-1,d.month-1 if d.month>1 else 12,1)
        pair=by_date.get(prevmonth.isoformat());oldpair=by_date.get(date(prevmonth.year-1,prevmonth.month,1).isoformat());base=by_date.get(prior)
        if base and pair and oldpair and float(base['value'])>0 and float(oldpair['value'])>0:
            yoy=(float(a['value'])/float(base['value'])-1)*100;old=(float(pair['value'])/float(oldpair['value'])-1)*100;s=1 if yoy<=old-.2 else -1 if yoy>=old+.2 else 0
            macro+=s;economic_count+=1
            fact('inflation','macro','물가 상승률의 변화',dict(yoy_pct=round(yoy,3),previous_yoy_pct=round(old,3)),s,'CPI 전년 동월 대비 상승률이 전월보다 0.2%p 이상 둔화 +1 / 가속 −1','FRED · CPIAUCSL',a['observed_on'],'https://fred.stlouisfed.org/series/CPIAUCSL')
    rows=observations('fred','UNRATE',70)
    if len(rows)>=4:
        a=rows[-1];d=date.fromisoformat(a['observed_on']);month=(d.year*12+d.month-1)-3;target=date(month//12,month%12+1,1).isoformat();b=next((r for r in rows if r['observed_on']==target),None)
        if b:
            delta=float(a['value'])-float(b['value']);s=-1 if delta>=.3-1e-8 else 1 if delta<=-.2+1e-8 else 0;macro+=s;economic_count+=1
            fact('employment','macro','실업률의 3개월 변화',dict(value=float(a['value']),reference=float(b['value']),change_pp=round(delta,3),reference_date=b['observed_on']),s,'3개월 전보다 +0.3%p 이상 −1 / −0.2%p 이하 +1 · 경기침체 판정 공식 아님','FRED · UNRATE',a['observed_on'],'https://fred.stlouisfed.org/series/UNRATE')
    if economic_count<2:blocks.append('최신 FRED 경제지표 중 비교 가능한 항목 2개 이상이 필요해요.')
    used={f['key'] for f in facts}
    for key,label in [('rates','금리 변화'),('inflation','물가 상승률 변화'),('employment','실업률 변화')]:
        if key not in used:warnings.append(label+' 비교에 필요한 관측이 부족하거나 오래돼 해당 점수에서 제외했어요.')
    if region=='KR':warnings.append('미국 금리·물가·고용을 국제 환경으로 사용해요. 국내 거시경제 전체를 반영하지 않아요.')
    fundamental=0;financial_ready=False
    if financial and financial.get('collected_at',now+1)<=now:
        period=financial.get('period',{});end=period.get('end','')
        sec=region=='US' and financial.get('source')=='SEC EDGAR'
        supported=sec or (region=='KR' and financial.get('source')=='OpenDART')
        max_age=450 if sec and period.get('kind')=='annual' else 210
        if supported and end and 0<=(today-date.fromisoformat(end)).days<=max_age and now-financial['collected_at']<=7*86400:
            for key,row in financial.get('metrics',{}).items():
                a,b=finite(row.get('current')),finite(row.get('previous'));receipt=row.get('receipt','')
                currency=row.get('currency')
                if key not in ('revenue','operating_profit') or a is None or b is None:continue
                if sec:
                    url=filing_url(financial.get('cik',''),receipt)
                    if currency not in CURRENCIES or currency!=financial.get('currency') or not url or url!=row.get('url'):continue
                    if not row.get('filed') or row['filed']>datetime.fromtimestamp(now,ZoneInfo('America/New_York')).date().isoformat():continue
                    source='SEC EDGAR · '+row.get('taxonomy','')+':'+row.get('concept','')
                else:
                    if currency!='KRW':continue
                    source='OpenDART · '+row.get('account','');url='https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt
                if key=='revenue':s=1 if b>0 and a/b>=1.05 else -1 if b>0 and a/b<=.95 else 0
                else:s=-1 if a<0 else 1 if a>0 and (b<=0 or a/b>=1.1) else -1 if b>0 and a/b<=.9 else 0
                fundamental+=s;financial_ready=True
                values=dict(current=a,previous=b,currency=currency,period=period.get('label'),basis=financial.get('basis'))
                if sec:values.update(previous_period=row.get('previous_start','')+' ~ '+row.get('previous_end',''),filed=row['filed'],form=row.get('form',''))
                fact(key,'disclosure','공시 매출 비교' if key=='revenue' else '공시 영업이익 비교',values,s,'전년 동일 기간 매출 ±5%, 영업이익 ±10%·흑자/적자 전환 기준 · 미래 실적 예상 아님',source,end,url)
        if sec and period.get('kind')=='annual':warnings.append('SEC 공시 실적은 연간 비교예요. 최근 분기 실적으로 해석하지 마세요.')
    if not financial_ready:warnings.append('동일 기간 비교 공시 실적이 없어 공시 점수는 제외했어요. 공시 미발견을 중립·호재로 해석하지 않아요.')
    elif len([f for f in facts if f['group']=='disclosure'])<2:warnings.append('매출·영업이익 중 일부 항목만 비교 가능해 공시 점수에 부분 반영했어요.')
    reviews=[dict(title=d['title'],url=d['url'],published_on=d.get('published_on'),published_at=d.get('published_at')) for d in documents[:5]]
    if reviews:warnings.append('최근 공시 제목은 원문 검토용이에요. 제목만으로 호재·악재 점수를 부여하지 않아요.')
    score=technical+market+macro+fundamental;state=classify(score,technical,not blocks and market_ready)
    return dict(version=VERSION,state=state,decision=LABELS[state],score=score,technical=technical,
                groups=dict(technical=technical,market=market,macro=macro,disclosure=fundamental if financial_ready else None),
                coverage=dict(technical=not any('일봉' in b or '종가' in b for b in blocks),market=market_ready,macro=economic_count>=2,disclosure=financial_ready),
                day=clean[-1]['day'] if clean else None,expected_day=expected_day,generated_at=now,
                reasons=[f['title'] for f in facts if f['score']>0][:4],counter_reasons=[f['title'] for f in facts if f['score']<0][:4],
                facts=facts,review_documents=reviews,warnings=warnings,blocks=blocks,method=METHOD,
                note='종목은 완료 일봉, 시장은 최신 일별 관측을 사용해요. 자료별 기준일이 달라요. 관측을 조합한 참고 신호이며 상승장·하락장 시작이나 미래 수익을 확정하지 않아요.',
                thresholds='합계 +5 이상·종목 추세 +3 이상: 상승 / −5 이하·종목 추세 −3 이하: 하락 / 나머지 혼조. 필수 자료 부족·노후 시 보류.')


class ResearchSignals:
    def __init__(self,research,push=None):
        self.research=research;self.accounts=research.accounts;self.database=research.database;self.push=push
        self.slot=threading.Lock()
        with closing(self.database.connect()) as db,db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS research_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,symbol TEXT NOT NULL,fingerprint TEXT NOT NULL,
                created REAL NOT NULL,body TEXT NOT NULL,evidence TEXT NOT NULL
              );
              CREATE INDEX IF NOT EXISTS research_reports_symbol ON research_reports(symbol,id);
              CREATE TABLE IF NOT EXISTS research_signal_current (
                symbol TEXT PRIMARY KEY,report_id INTEGER,next_eval REAL NOT NULL DEFAULT 0,
                lease_until REAL NOT NULL DEFAULT 0,evaluated_at REAL NOT NULL DEFAULT 0
              );
              CREATE TABLE IF NOT EXISTS research_preferences (
                user_id INTEGER PRIMARY KEY REFERENCES users(id),enabled INTEGER NOT NULL,updated REAL NOT NULL
              );
              CREATE TABLE IF NOT EXISTS research_deliveries (
                user_id INTEGER NOT NULL,symbol TEXT NOT NULL,state TEXT NOT NULL,candidate TEXT NOT NULL,
                since REAL NOT NULL,checked REAL NOT NULL,sent REAL NOT NULL DEFAULT 0,
                PRIMARY KEY(user_id,symbol)
              );
            ''')
            for stock in CATALOG:db.execute('INSERT INTO research_signal_current(symbol) VALUES(?) ON CONFLICT(symbol) DO NOTHING',(stock['symbol'],))
            # Also recover an update collected before a restart or during rollout.
            dirty=[r[0] for r in db.execute('SELECT c.symbol FROM research_signal_current c JOIN research_financials f ON c.symbol=f.symbol WHERE f.collected_at>c.evaluated_at')]
            for symbol in dirty:db.execute('UPDATE research_signal_current SET next_eval=-1 WHERE symbol=?',(symbol,))
        self.research.on_financial_update=self.financial_updated
        self.forward=ResearchForward(research,VERSION,(analyze,classify,_rsi,_dmi))

    def financial_updated(self,symbol,now):
        with closing(self.database.connect()) as db,db:db.execute('UPDATE research_signal_current SET next_eval=-1 WHERE symbol=?',(symbol,))

    def preference(self,user_id,enabled=None):
        with closing(self.database.connect()) as db,db:
            if enabled is not None:
                db.execute('BEGIN IMMEDIATE')
                if type(enabled) is not bool:raise ValueError('신호 알림 설정을 확인해 주세요.')
                db.execute('INSERT INTO research_preferences(user_id,enabled,updated) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,updated=excluded.updated',(user_id,int(enabled),time.time()))
                if not enabled:
                    db.execute("UPDATE push_jobs SET status='cancelled' WHERE status IN ('pending','sending') AND subscription_id IN (SELECT id FROM push_subscriptions WHERE user_id=?) AND payload LIKE ?",(user_id,'%"kind": "research"%'))
            row=db.execute('SELECT enabled FROM research_preferences WHERE user_id=?',(user_id,)).fetchone()
        return dict(enabled=bool(row and row[0]),note='등록한 보유 종목만 감시해요. 처음 켠 상태는 기준으로 저장하고, 이후 상승·하락 변화가 10분 이상 유지되면 종목당 하루 최대 1회 알려요.')

    def snapshot(self,symbol):
        with closing(self.database.connect()) as db:
            current=db.execute('SELECT * FROM research_signal_current WHERE symbol=?',(symbol,)).fetchone()
            reports=db.execute('SELECT id,created,body FROM research_reports WHERE symbol=? ORDER BY id DESC LIMIT 6',(symbol,)).fetchall()
        if not reports:return dict(state='hold',decision='분석 준비 중',version=VERSION,facts=[],blocks=['서버가 지원 종목을 순서대로 분석 중이에요. 최초 준비에는 수분 걸릴 수 있어요.'],warnings=[],method=METHOD)
        result=json.loads(reports[0]['body']);result.update(id=reports[0]['id'],evaluated_at=current['evaluated_at'] if current else 0,
            history=[dict(id=r['id'],created=r['created'],state=json.loads(r['body'])['state'],decision=json.loads(r['body'])['decision'],score=json.loads(r['body'])['score']) for r in reports[1:]])
        # A stopped worker must not leave a directional cached signal presented as current.
        if not current or time.time()-current['evaluated_at']>1800:
            result=dict(result,state='hold',decision='판단 보류 · 분석 갱신 지연',blocks=result['blocks']+['최근 30분 이내 종합 점검이 완료되지 않았어요. 아래 수치는 마지막 분석 기록이에요.'])
        result['forward']=self.forward.snapshot(symbol)
        return result

    def evaluate(self,symbol,now):
        info=schedule(symbol,now-2700);expected=datetime.fromtimestamp(info['previous_close_at'],ZoneInfo(info['timezone'])).date().isoformat()
        bars=self.research.market.daily_history(symbol)[-100:]
        with closing(self.database.connect()) as db:
            observations=[dict(r) for r in db.execute('SELECT * FROM research_observations ORDER BY observed_on DESC,first_seen DESC LIMIT 7000')]
            row=db.execute('SELECT body FROM research_financials WHERE symbol=?',(symbol,)).fetchone()
            docs=[dict(r) for r in db.execute('SELECT * FROM research_documents WHERE symbol=? AND first_seen<=? ORDER BY first_seen DESC LIMIT 5',(symbol,now))]
        series={}
        for row_ob in observations:series.setdefault(row_ob['source']+':'+row_ob['series'],[]).append(row_ob)
        financial=json.loads(row['body']) if row else None
        result=analyze(symbol,bars,series,financial,docs,now,expected)
        # Store actual calculated evidence and rules, not a generated AI rationale.
        evidence=dict(bars=[b for b in bars if b['day']<=expected],
                      series={key:sorted(rows,key=lambda r:(r['observed_on'],r['first_seen']))[-80:] for key,rows in series.items()},
                      facts=result['facts'],financial=financial,documents=docs)
        fingerprint=sha256(json.dumps({k:v for k,v in result.items() if k not in ('generated_at',)},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT r.id,r.fingerprint FROM research_reports r JOIN research_signal_current c ON c.report_id=r.id WHERE c.symbol=?',(symbol,)).fetchone()
            if previous and previous['fingerprint']==fingerprint:report_id=previous['id']
            else:
                report_id=db.execute('INSERT INTO research_reports(symbol,fingerprint,created,body,evidence) VALUES(?,?,?,?,?) RETURNING id',(symbol,fingerprint,now,json.dumps(result,ensure_ascii=False),json.dumps(evidence,ensure_ascii=False))).fetchone()[0]
                db.execute('DELETE FROM research_reports WHERE symbol=? AND id NOT IN (SELECT id FROM research_reports WHERE symbol=? ORDER BY id DESC LIMIT 50)',(symbol,symbol))
            db.execute('UPDATE research_signal_current SET report_id=?,evaluated_at=?,next_eval=CASE WHEN next_eval<0 THEN ? ELSE ? END,lease_until=0 WHERE symbol=?',(report_id,now,now+15,now+600,symbol))
            self.forward.record(db,symbol,report_id,result,evidence,now)
        return report_id,result

    def notify(self,symbol,report_id,result,now):
        if not self.push or not self.push.enabled:return
        with closing(self.database.connect()) as db:
            users=[dict(r) for r in db.execute('SELECT users.id,users.username,p.updated FROM users JOIN research_preferences p ON users.id=p.user_id WHERE p.enabled=1')]
        for user in users:
            from database import Database
            portfolio=Database(self.accounts.directory/f"portfolio-{user['id']}.sqlite3",f"fintech_user_{user['id']}",self.database.url)
            with closing(portfolio.connect()) as db:
                row = db.execute('SELECT * FROM holdings WHERE symbol=?',(symbol,)).fetchone()
                if not row or dict(row).get('archived'):continue
            state=result['state'];fire=False
            with closing(self.database.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                row=db.execute('SELECT * FROM research_deliveries WHERE user_id=? AND symbol=?',(user['id'],symbol)).fetchone()
                if not row or row['checked']<user['updated']:
                    db.execute('INSERT INTO research_deliveries(user_id,symbol,state,candidate,since,checked,sent) VALUES(?,?,?,?,?,?,0) ON CONFLICT(user_id,symbol) DO UPDATE SET state=excluded.state,candidate=excluded.candidate,since=excluded.since,checked=excluded.checked',(user['id'],symbol,state,state,now,now));continue
                if state not in ('rise','fall'):
                    db.execute('UPDATE research_deliveries SET state=?,candidate=?,since=?,checked=? WHERE user_id=? AND symbol=?',(state,state,now,now,user['id'],symbol));continue
                if state==row['state']:
                    db.execute('UPDATE research_deliveries SET candidate=?,since=?,checked=? WHERE user_id=? AND symbol=?',(state,now,now,user['id'],symbol));continue
                if state!=row['candidate']:
                    db.execute('UPDATE research_deliveries SET candidate=?,since=?,checked=? WHERE user_id=? AND symbol=?',(state,now,now,user['id'],symbol));continue
                fire=now-row['since']>=600 and now-row['sent']>=86400
            if fire:
                with closing(self.database.connect()) as db:
                    active=db.execute('SELECT enabled,updated FROM research_preferences WHERE user_id=?',(user['id'],)).fetchone()
                if not active or not active['enabled'] or active['updated']!=user['updated']:continue
                positives=[f for f in result['facts'] if (f['score']>0 if state=='rise' else f['score']<0)]
                reason=' · '.join(f"{f['title']} {f['score']:+d}점" for f in positives[:2])
                body=f"{result['day']} 완료 일봉 기준 · {reason}. 합계 {result['score']:+d}점. 참고 신호이며 매매 지시가 아니에요."
                queued=self.push.queue(user,4_000_000_000_000+report_id,now,BY_SYMBOL[symbol]['name']+' · '+LABELS[state],body,kind='research',url='/#research/'+symbol)
                if not queued:
                    with closing(self.database.connect()) as db:
                        queued=bool(db.execute('SELECT j.id FROM push_jobs j JOIN push_subscriptions p ON p.id=j.subscription_id WHERE p.user_id=? AND j.alert_id=?',(user['id'],4_000_000_000_000+report_id)).fetchone())
                if queued:
                    with closing(self.database.connect()) as db,db:db.execute('UPDATE research_deliveries SET state=?,checked=?,sent=? WHERE user_id=? AND symbol=?',(state,now,now,user['id'],symbol))

    def step(self,now=None):
        now=time.time() if now is None else now
        if not self.research.enabled or not self.slot.acquire(False):return
        try:
            with closing(self.database.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                row=db.execute('SELECT symbol FROM research_signal_current WHERE next_eval<=? AND lease_until<=? ORDER BY next_eval,symbol LIMIT 1',(now,now)).fetchone()
                if not row:return
                symbol=row['symbol'];db.execute('UPDATE research_signal_current SET lease_until=? WHERE symbol=?',(now+90,symbol))
            try:
                report_id,result=self.evaluate(symbol,now)
                self.notify(symbol,report_id,result,now)
            except Exception:
                # Persist a bounded retry; cached report is held after 30 minutes.
                with closing(self.database.connect()) as db,db:db.execute('UPDATE research_signal_current SET next_eval=?,lease_until=0 WHERE symbol=?',(now+120,symbol))
                raise
        finally:self.slot.release()
