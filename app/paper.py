"""Account-scoped forward paper trading. No brokerage orders or historical fills."""
from contextlib import closing
from decimal import Decimal, InvalidOperation
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import time
import uuid

from catalog import BY_SYMBOL, supported_symbol
from market_schedule import calendar
import signals
from tranches import execute as execute_tranche

PUSH_BASE = 1_000_000_000_000
MAX_STRATEGIES = 6
ACTIVE = '(enabled=1 OR active_slot=1)'
BUILTIN_TEMPLATES={'trend':'상승 추세 조합','downtrend':'하락 추세 조합','rsi':'RSI 30 / 70','average':'20일 평균선 전환','volume':'거래량 동반 추세'}
VISIBLE = "NOT EXISTS (SELECT 1 FROM app_settings trash WHERE trash.name='paper-trash:' || CAST(paper_strategies.id AS TEXT))"
MODELS = {'rsi':'주가 온도로 사고팔기','ma_cross':'짧은 흐름과 긴 흐름 비교하기','price_ma':'가격과 평균 가격 비교하기',
          'signals':'내 상승·하락 신호', 'trade_rule':'내 매수·매도 규칙'}


def is_alert_rule(config):
    return config['model'] in ('signals', 'trade_rule') and not config.get('simulate')


def decimal(value, low, high):
    if isinstance(value, bool):
        raise ValueError('가상 투자금을 숫자로 입력하세요.')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('가상 투자금을 숫자로 입력하세요.') from None
    if not number.is_finite() or not low <= number <= high:
        raise ValueError('가상 투자금이 허용 범위를 벗어났습니다.')
    return number


def validate(data):
    model = data.get('model')
    if not isinstance(model,str) or model not in MODELS:
        raise ValueError('신호 전략을 선택하세요.')
    params = data.get('params')
    if not isinstance(params,dict):
        raise ValueError('전략의 매수·매도 기준을 확인하세요.')
    if model in ('signals', 'trade_rule'):
        clean = signals.validate_trade(params) if model == 'trade_rule' else signals.validate(params)
        simulate = data.get('simulate', False)
        if type(simulate) is not bool:
            raise ValueError('가상 매매 사용 여부를 확인하세요.')
        if simulate and not all(c['enabled'] for c in clean.values()):
            raise ValueError('가상 매매에는 매수 조건과 매도 조건을 모두 설정해 주세요.')
    elif model == 'rsi':
        if set(params) != {'buy','sell'}:
            raise ValueError('살 때와 팔 때의 주가 온도을 확인하세요.')
        clean = {key:float(decimal(params[key],0,100)) for key in ('buy','sell')}
        if clean['buy'] >= clean['sell']:
            raise ValueError('살 때의 주가 온도은 팔 때의 주가 온도보다 낮아야 합니다.')
    else:
        keys = ('fast','slow') if model == 'ma_cross' else ('period',)
        if set(params) != set(keys):
            raise ValueError('평균 가격을 계산할 기간을 확인하세요.')
        clean = {}
        for key in keys:
            number = decimal(params[key],2,250)
            if number != int(number):
                raise ValueError('평균 가격을 계산할 기간은 장이 열린 날 수를 정수로 입력해 주세요.')
            clean[key] = int(number)
        if model == 'ma_cross' and clean['fast'] >= clean['slow']:
            raise ValueError('단기 기간은 장기 기간보다 작아야 합니다.')
    name=data.get('name','')
    if not isinstance(name,str) or len(name.strip())>40 or any(ord(c)<32 for c in name):
        raise ValueError('전략 이름은 줄바꿈 없이 40자 이내로 입력하세요.')
    result = dict(name=name.strip(),model=model,params=clean,
        krw_budget=str(decimal(data.get('krw_budget','1000000'),1,1_000_000_000)),
        usd_budget=str(decimal(data.get('usd_budget','1000'),1,1_000_000)),
        fee_bps='0', slippage_bps='0')
    if model in ('signals', 'trade_rule'):
        result['simulate'] = simulate
        if not simulate:
            result.update(krw_budget='0', usd_budget='0')
    if model=='trade_rule':
        average=data.get('reference_average')
        result['reference_average']=str(decimal(average,Decimal('.00000001'),Decimal('1e12'))) if average not in (None,'') else None
        if clean['sell']['returns']['enabled'] and not simulate and result['reference_average'] is None:
            raise ValueError('수익·손실 알림을 사용하려면 평균 매수가를 입력하세요.')
    return result


def decision(config, snapshot, bars):
    """Indicators contain only bars up to the signal day; no next-day prices."""
    params, model = config['params'], config['model']
    if model == 'trade_rule':
        return signals.trade_decision(params, snapshot, bars)
    if model == 'signals':
        return signals.decision(params, snapshot, bars)
    if model == 'rsi':
        value = snapshot.get('rsi')
        if value is None:
            return None,None,dict(reason='주가 온도를 계산할 가격이 부족해요')
        value = float(decimal(value,0,100))
        return value <= params['buy'],value >= params['sell'],dict(rsi=value)
    rows = [bar for bar in bars if bar['day'] <= snapshot['day']]
    if not rows or rows[-1]['day'] != snapshot['day']:
        return None,None,dict(reason='그날 장이 끝난 가격을 기다리고 있어요')
    prices = [float(decimal(b['price'],Decimal('0.00000001'),Decimal('1e12'))) for b in rows]
    required = params['slow'] if model == 'ma_cross' else params['period']
    if len(prices) < required + 1:
        return None,None,dict(reason=f'{required+1}일 이상의 장 마감 가격이 필요해요',bars=len(prices))
    def mean(period, previous=False):
        end = len(prices) - int(previous)
        return sum(prices[end-period:end])/period
    if model == 'ma_cross':
        fast,slow = mean(params['fast']),mean(params['slow'])
        previous_fast,previous_slow = mean(params['fast'],True),mean(params['slow'],True)
        return (previous_fast <= previous_slow and fast > slow,
                previous_fast >= previous_slow and fast < slow,
                dict(fast=fast,slow=slow,previous_fast=previous_fast,previous_slow=previous_slow))
    moving,previous = mean(params['period']),mean(params['period'],True)
    return (prices[-2] <= previous and prices[-1] > moving,
            prices[-2] >= previous and prices[-1] < moving,
            dict(close=prices[-1],previous_close=prices[-2],average=moving,previous_average=previous))


def session_bounds(symbol,day):
    region = BY_SYMBOL[symbol]['region']
    cal = calendar(region,int(day[:4]))
    if not cal.is_session(day):
        raise ValueError('거래소 거래일에 해당하는 일봉만 사용할 수 있습니다.')
    close = cal.session_close(day).timestamp()
    expires = cal.session_close(cal.next_session(day)).timestamp()+3600
    return close,expires


def pack_strategy(row):
    row['active_slot']=1 if row.get('enabled') or row.get('active_slot') else None
    row['config']=json.loads(row['config'])
    return row


def value_positions(positions):
    groups={}
    for p in positions:
        initial,cash,qty,price=map(Decimal,(p['initial'],p['cash'],p['quantity'],p['last_price']))
        equity=cash+qty*price
        p.update(currency=BY_SYMBOL[p['symbol']]['currency'],name=BY_SYMBOL[p['symbol']]['name'],equity=str(equity),pnl=str(equity-initial),return_pct=str((equity/initial-1)*100 if initial else Decimal(0)),pending=json.loads(p['pending']) if p['pending'] else None)
        if p['pending']:
            cal=calendar(BY_SYMBOL[p['symbol']]['region'],int(p['last_day'][:4]))
            p['next_session_open']=cal.session_open(cal.next_session(p['last_day'])).timestamp()
        group=groups.setdefault(p['currency'],dict(initial=Decimal(0),equity=Decimal(0)))
        group['initial']+=initial;group['equity']+=equity
    for group in groups.values():
        group.update(pnl=group['equity']-group['initial'],return_pct=(group['equity']/group['initial']-1)*100 if group['initial'] else Decimal(0))
    return positions,{key:{field:str(value) for field,value in group.items()} for key,group in groups.items()}


class Paper:
    def __init__(self,database):
        self.database = database
        with closing(self.database.connect()) as db,db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS app_settings (name TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS paper_strategies (
                    id INTEGER PRIMARY KEY, active_slot INTEGER UNIQUE CHECK(active_slot=1),
                    created REAL NOT NULL, stopped REAL, config TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS paper_positions (
                    strategy_id INTEGER NOT NULL REFERENCES paper_strategies(id), symbol TEXT NOT NULL,
                    initial TEXT NOT NULL, cash TEXT NOT NULL, quantity TEXT NOT NULL, cost TEXT NOT NULL,
                    last_price TEXT NOT NULL, last_quote REAL NOT NULL, last_day TEXT NOT NULL,
                    status TEXT NOT NULL, pending TEXT NOT NULL, PRIMARY KEY(strategy_id,symbol)
                );
                CREATE TABLE IF NOT EXISTS paper_events (
                    id INTEGER PRIMARY KEY, strategy_id INTEGER NOT NULL REFERENCES paper_strategies(id),
                    symbol TEXT NOT NULL, kind TEXT NOT NULL, observed REAL NOT NULL, created REAL NOT NULL,
                    details TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS paper_events_strategy ON paper_events(strategy_id,id);
                CREATE INDEX IF NOT EXISTS paper_events_created ON paper_events(created);
            ''')
            # Legacy active_slot=1 rows remain readable by an overlapping old deployment.
            db.execute('BEGIN IMMEDIATE')
            if 'enabled' not in db.columns('paper_strategies'):
                db.execute('ALTER TABLE paper_strategies ADD COLUMN enabled INTEGER NOT NULL DEFAULT 0')

    def start(self,data,source_rule_id=None):
        config = validate(data)
        if source_rule_id is not None:
            config['source_rule_id'] = source_rule_id
        symbols = data.get('symbols')
        if not isinstance(symbols,list) or not 1 <= len(symbols) <= 100:
            raise ValueError('신호 전략을 적용할 종목을 1~100개 체크하세요.')
        if config['model']=='trade_rule' and len(symbols)>1:
            if config['params']['sell']['returns']['enabled']:
                raise ValueError('평단가 기준 조건은 종목을 하나만 선택했을 때 사용할 수 있어요.')
            config['reference_average']=None
        symbols = [supported_symbol(s) for s in symbols]
        if len(set(symbols)) != len(symbols):
            raise ValueError('중복 없이 종목을 선택하세요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            active=db.execute('SELECT id,config FROM paper_strategies WHERE '+ACTIVE).fetchall()
            same_mode=[row for row in active if is_alert_rule(json.loads(row['config'])) == is_alert_rule(config)]
            if len(same_mode)>=MAX_STRATEGIES:
                raise ValueError(f'알림 규칙과 가상 매매는 각각 최대 {MAX_STRATEGIES}개까지 운용할 수 있어요.')
            def signature(value):
                result={k:v for k,v in value.items() if k not in ('name','fee_bps','slippage_bps','source_rule_id')}
                if result.get('model')=='trade_rule':result['params']=signals.validate_trade(result['params'])
                for key in ('krw_budget','usd_budget'):
                    result[key]=str(Decimal(result[key]).normalize())
                return result
            for row in active:
                existing={r[0] for r in db.execute('SELECT symbol FROM paper_positions WHERE strategy_id=?',(row['id'],))}
                if existing==set(symbols) and signature(json.loads(row['config']))==signature(config):
                    raise ValueError('같은 종목과 기준의 전략을 이미 운용 중입니다. 다른 기준으로 설정하세요.')
            for symbol in symbols:
                row = db.execute('SELECT * FROM holdings WHERE symbol=?',(symbol,)).fetchone()
                if not row or dict(row).get('archived'):
                    raise ValueError('내 포트폴리오에 등록한 종목만 선택하세요.')
            now = time.time()
            strategy_id = db.execute('INSERT INTO paper_strategies(active_slot,created,config,enabled) VALUES(NULL,?,?,1) RETURNING id',
                (now,json.dumps(config,allow_nan=False))).fetchone()[0]
            for symbol in symbols:
                budget = config['krw_budget' if BY_SYMBOL[symbol]['currency']=='KRW' else 'usd_budget']
                db.execute('INSERT INTO paper_positions VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (strategy_id,symbol,budget,budget,'0','0','0',0,'','장이 끝난 뒤 새 가격을 기다려요',''))
        return dict(id=strategy_id)

    def template_trash(self):
        with closing(self.database.connect()) as db:
            return [json.loads(r['value']) for r in db.execute("SELECT value FROM app_settings WHERE name LIKE 'template-trash:%' ORDER BY name")]

    def templates(self):
        hidden={r['id'] for r in self.template_trash()}
        with closing(self.database.connect()) as db:
            row=db.execute('SELECT value FROM app_settings WHERE name=?',('trade_templates',)).fetchone()
        return [r for r in (json.loads(row['value']) if row else []) if r['id'] not in hidden]

    def delete_template(self,template_id):
        if not isinstance(template_id,str) or not 1<=len(template_id)<=64:raise ValueError('삭제할 투자룰 예시를 선택하세요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT value FROM app_settings WHERE name=?',('trade_templates',)).fetchone()
            personal=next((r for r in (json.loads(row['value']) if row else []) if r['id']==template_id),None)
            if template_id not in BUILTIN_TEMPLATES and not personal:raise ValueError('이 계정의 투자룰 예시만 삭제할 수 있어요.')
            item=dict(id=template_id,name=BUILTIN_TEMPLATES.get(template_id) or personal['name'],builtin=template_id in BUILTIN_TEMPLATES,deleted_at=time.time())
            db.execute('INSERT INTO app_settings(name,value) VALUES(?,?) ON CONFLICT(name) DO NOTHING',('template-trash:'+template_id,json.dumps(item)))

    def restore_template(self,template_id):
        if not isinstance(template_id,str) or not 1<=len(template_id)<=64:raise ValueError('복원할 예시를 선택하세요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            key='template-trash:'+template_id
            if not db.execute('SELECT 1 FROM app_settings WHERE name=?',(key,)).fetchone():raise ValueError('이 계정의 휴지통에서 선택하세요.')
            row=db.execute('SELECT value FROM app_settings WHERE name=?',('trade_templates',)).fetchone()
            hidden={json.loads(r['value'])['id'] for r in db.execute("SELECT value FROM app_settings WHERE name LIKE 'template-trash:%'")}
            active=[r for r in (json.loads(row['value']) if row else []) if r['id'] not in hidden]
            if template_id not in BUILTIN_TEMPLATES and len(active)>=20:raise ValueError('내 투자룰은 20개까지 사용할 수 있어요. 다른 항목을 정리한 뒤 복원하세요.')
            db.execute('DELETE FROM app_settings WHERE name=?',(key,))

    def save_template(self,data):
        name=data.get('name')
        if not isinstance(name,str) or not 1<=len(name.strip())<=40 or any(ord(c)<32 for c in name):
            raise ValueError('템플릿 이름을 1~40자로 입력하세요.')
        params=signals.validate_trade(data.get('params'))
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT value FROM app_settings WHERE name=?',('trade_templates',)).fetchone()
            rows=json.loads(row['value']) if row else []
            hidden={json.loads(r['value'])['id'] for r in db.execute("SELECT value FROM app_settings WHERE name LIKE 'template-trash:%'")}
            if sum(r['id'] not in hidden for r in rows)>=20:raise ValueError('사용자 템플릿은 계정당 최대 20개입니다.')
            item=dict(id=str(uuid.uuid4()),name=name.strip(),params=params,created=time.time())
            rows.append(item)
            db.execute('INSERT INTO app_settings(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',('trade_templates',json.dumps(rows,allow_nan=False)))
        return item

    def simulate_rule(self, data):
        rule_id=data.get('id')
        if type(rule_id) is not int or rule_id < 1:
            raise ValueError('시뮬레이터로 불러올 규칙을 선택하세요.')
        with closing(self.database.connect()) as db:
            row=db.execute('SELECT config FROM paper_strategies WHERE id=? AND '+VISIBLE,(rule_id,)).fetchone()
            if not row:
                raise ValueError('이 계정에 저장된 규칙을 선택하세요.')
            config=json.loads(row['config'])
            if config['model'] != 'trade_rule' or config.get('simulate'):
                raise ValueError('매수·매도 알림 규칙을 선택하세요.')
            symbols=[r[0] for r in db.execute('SELECT symbol FROM paper_positions WHERE strategy_id=? ORDER BY symbol',(rule_id,))]
        # Conditions and stocks come from the owned saved rule, never client replacements.
        return self.start(dict(name=config['name'],model='trade_rule',params=config['params'],simulate=True,
                               symbols=symbols,krw_budget=data.get('krw_budget','1000000'),
                               usd_budget=data.get('usd_budget','1000')),source_rule_id=rule_id)

    def event(self,db,strategy,symbol,kind,observed,details,now):
        return db.execute('INSERT INTO paper_events(strategy_id,symbol,kind,observed,created,details) VALUES(?,?,?,?,?,?) RETURNING id',
            (strategy,symbol,kind,observed,now,json.dumps(details,allow_nan=False))).fetchone()[0]

    def update(self,data):
        """Revise future conditions atomically; never rewrite the trading ledger."""
        strategy_id=data.get('id');revision=data.get('revision');settings=data.get('settings')
        sync=data.get('sync_simulations')
        if type(strategy_id) is not int or strategy_id<1 or type(revision) is not int or revision<0 or type(sync) is not bool:
            raise ValueError('수정할 룰과 적용 범위를 확인하세요.')
        if not isinstance(settings,dict) or set(settings)-{'name','params','reference_average'} or not {'name','params'}<=set(settings):
            raise ValueError('이름과 매수·매도 조건만 수정할 수 있어요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM paper_strategies WHERE id=? AND '+ACTIVE+' AND '+VISIBLE,(strategy_id,)).fetchone()
            if not row:raise ValueError('이 계정에서 감시 중인 룰을 선택하세요.')
            old=json.loads(row['config'])
            if old['model'] not in MODELS:raise ValueError('수정 가능한 룰을 선택하세요.')
            if old.get('revision',0)!=revision:raise ValueError('다른 화면에서 설정이 바뀌었어요. 다시 불러온 뒤 수정하세요.')
            linked=[]
            if is_alert_rule(old):
                for other in db.execute('SELECT * FROM paper_strategies WHERE '+ACTIVE+' AND '+VISIBLE).fetchall():
                    config=json.loads(other['config'])
                    if config.get('simulate') and config.get('source_rule_id')==strategy_id:linked.append((other,config))
            if sync:
                versions=data.get('linked_versions')
                expected=[dict(id=r['id'],revision=c.get('revision',0)) for r,c in linked]
                if (not isinstance(versions,list) or any(not isinstance(v,dict) or set(v)!={'id','revision'} or type(v['id']) is not int or type(v['revision']) is not int for v in versions)
                        or sorted(versions,key=lambda x:x['id'])!=sorted(expected,key=lambda x:x['id'])):
                    raise ValueError('연결된 가상 매매가 바뀌었어요. 다시 불러온 뒤 수정하세요.')
            targets=[(row,old)]+(linked if sync else [])
            prepared=[]
            source_symbols={r[0] for r in db.execute('SELECT symbol FROM paper_positions WHERE strategy_id=?',(strategy_id,))}
            now=time.time()
            for target,previous in targets:
                symbols={r[0] for r in db.execute('SELECT symbol FROM paper_positions WHERE strategy_id=?',(target['id'],))}
                if symbols!=source_symbols:raise ValueError('연결된 가상 매매의 종목이 달라 함께 수정할 수 없어요.')
                candidate=dict(previous,**settings)
                if is_alert_rule(previous):candidate.update(krw_budget='1000000',usd_budget='1000')
                config=validate(candidate)
                if config['model']=='trade_rule' and len(symbols)>1:
                    if config['params']['sell']['returns']['enabled']:raise ValueError('평단가 기준 조건은 종목을 하나만 선택했을 때 사용할 수 있어요.')
                    config['reference_average']=None
                if previous.get('source_rule_id'):config['source_rule_id']=previous['source_rule_id']
                config.update(revision=previous.get('revision',0)+1,effective_after=now)
                prepared.append((target,previous,config))
            # All targets validate before the first write, including paired simulator conditions.
            for target,previous,config in prepared:
                positions=[dict(p) for p in db.execute('SELECT * FROM paper_positions WHERE strategy_id=?',(target['id'],))]
                runtime={}
                for position in positions:
                    symbol=position['symbol']
                    for prefix in ('split-plan:','return-band:','rule-monitor:'):
                        key=prefix+str(target['id'])+':'+symbol
                        value=db.execute('SELECT value FROM app_settings WHERE name=?',(key,)).fetchone()
                        if value:runtime[key]=value[0]
                        db.execute('DELETE FROM app_settings WHERE name=?',(key,))
                    self.event(db,target['id'],symbol,'config_update',now,
                        dict(before=previous,after=config,cancelled_pending=position['pending'],note='설정을 변경했어요. 이전 거래·현금·보유 수량은 유지하고 변경 이후 새 시세부터 적용합니다. 미체결 대기는 취소하고 분할 횟수는 남은 자산 기준으로 다시 시작해요.'),now)
                db.execute('INSERT INTO app_settings(name,value) VALUES(?,?)',
                    ('paper-revision:'+str(target['id'])+':'+str(config['revision']),json.dumps(dict(at=now,before=previous,after=config,positions=positions,runtime=runtime),allow_nan=False)))
                db.execute('UPDATE paper_strategies SET config=? WHERE id=?',(json.dumps(config,allow_nan=False),target['id']))
                db.execute("UPDATE paper_positions SET pending='',status=? WHERE strategy_id=?",('설정 변경 후 새 시세를 기다려요',target['id']))
        return dict(id=strategy_id,revision=revision+1,synced_ids=[r['id'] for r,c in linked] if sync else [])

    def stop(self,strategy_id):
        if type(strategy_id) is not int:
            raise ValueError('중지할 전략을 확인하세요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT id FROM paper_strategies WHERE id=? AND '+ACTIVE,(strategy_id,)).fetchone()
            if not row:
                raise ValueError('이 계정에서 운용 중인 전략을 선택하세요.')
            now=time.time()
            db.execute('UPDATE paper_strategies SET active_slot=NULL,enabled=0,stopped=? WHERE id=?',(now,strategy_id))
            db.execute("UPDATE paper_positions SET pending='',status='시험 중지 · 보유 주식은 마지막 확인한 가격으로 계산해요' WHERE strategy_id=?",(strategy_id,))
            self.event(db,strategy_id,'','stop',now,dict(note='아직 거래하지 않은 신호를 취소했어요. 가상 보유 주식과 기존 기록은 남겨두었어요.'),now)

    def delete(self,strategy_id):
        if type(strategy_id) is not int or not 0<strategy_id<2**63:raise ValueError('삭제할 룰 또는 시뮬레이터를 선택하세요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM paper_strategies WHERE id=?',(strategy_id,)).fetchone()
            if not row:raise ValueError('이 계정에 등록된 항목만 삭제할 수 있어요.')
            key='paper-trash:'+str(strategy_id);now=time.time()
            if not db.execute('SELECT 1 FROM app_settings WHERE name=?',(key,)).fetchone():
                db.execute('INSERT INTO app_settings(name,value) VALUES(?,?)',(key,json.dumps(dict(deleted_at=now))))
                db.execute('UPDATE paper_strategies SET enabled=0,active_slot=NULL,stopped=COALESCE(stopped,?) WHERE id=?',(now,strategy_id))
                db.execute("UPDATE paper_positions SET pending='',status='휴지통에 보관 중 · 감시 중지' WHERE strategy_id=?",(strategy_id,))
            return [r[0] for r in db.execute('SELECT id FROM paper_events WHERE strategy_id=?',(strategy_id,))]

    def restore(self,strategy_id):
        if type(strategy_id) is not int or not 0<strategy_id<2**63:raise ValueError('복원할 항목을 선택하세요.')
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM paper_strategies WHERE id=?',(strategy_id,)).fetchone():raise ValueError('이 계정의 항목만 복원할 수 있어요.')
            key='paper-trash:'+str(strategy_id)
            if not db.execute('SELECT 1 FROM app_settings WHERE name=?',(key,)).fetchone():raise ValueError('휴지통에 있는 항목을 선택하세요.')
            db.execute('DELETE FROM app_settings WHERE name=?',(key,))
            db.execute("UPDATE paper_positions SET status='복원됨 · 감시는 중지 상태예요' WHERE strategy_id=?",(strategy_id,))

    def symbols(self):
        with closing(self.database.connect()) as db:
            return [r[0] for r in db.execute('SELECT DISTINCT p.symbol FROM paper_positions p JOIN paper_strategies s ON s.id=p.strategy_id WHERE (s.enabled=1 OR s.active_slot=1)')]

    def expire_pending(self, now=None):
        """Expire signals even if the provider is offline or the exchange is closed."""
        now=time.time() if now is None else now
        count=0
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            rows=db.execute("SELECT p.* FROM paper_positions p JOIN paper_strategies s ON s.id=p.strategy_id WHERE (s.enabled=1 OR s.active_slot=1) AND p.pending<>''").fetchall()
            for row in rows:
                pending=json.loads(row['pending'])
                if now<=pending['expires']:continue
                self.event(db,row['strategy_id'],row['symbol'],'expired',pending['expires'],dict(signal_id=pending['signal_id'],note='신호 유효 기한까지 유효한 시세를 받지 못해 가상 거래하지 않았습니다.'),now)
                db.execute("UPDATE paper_positions SET pending='',status=? WHERE strategy_id=? AND symbol=?",('신호 기한이 지났어요. 다음 조건을 기다려요.',row['strategy_id'],row['symbol']))
                count+=1
        return count

    def monitor(self,db,strategy,symbol,channel,observed,now,buy=False,sell=False,reason=''):
        key='rule-monitor:'+str(strategy)+':'+symbol
        row=db.execute('SELECT value FROM app_settings WHERE name=?',(key,)).fetchone()
        value=json.loads(row['value']) if row else {}
        value[channel]=dict(checked_at=now,observed_at=observed,buy=buy,sell=sell,reason=reason)
        db.execute('INSERT INTO app_settings(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',(key,json.dumps(value)))

    def daily(self,symbol,snapshot,bars,now=None):
        now=time.time() if now is None else now
        close,expires=session_bounds(symbol,snapshot['day'])
        # The exchange calendar, rather than a provider's mismatched session end,
        # determines when this day may count as completed.
        if now < close+1800 or now > expires or snapshot.get('received_at',now) > now:
            return
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            for strategy in db.execute('SELECT * FROM paper_strategies WHERE '+ACTIVE).fetchall():
                config=json.loads(strategy['config'])
                if close <= max(strategy['created'],config.get('effective_after',0)):
                    continue
                position=db.execute('SELECT * FROM paper_positions WHERE strategy_id=? AND symbol=?',(strategy['id'],symbol)).fetchone()
                if not position or position['last_day'] >= snapshot['day'] or position['pending']:
                    continue
                config=json.loads(strategy['config'])
                buy,sell,readings=decision(config,snapshot,bars)
                self.monitor(db,strategy['id'],symbol,'daily',close,now,buy,sell,readings.get('reason',''))
                if is_alert_rule(config):
                    for side, hit in (('buy', buy), ('sell', sell)):
                        kind = 'signal_'+side
                        if hit and not db.execute('SELECT 1 FROM paper_events WHERE strategy_id=? AND symbol=? AND kind=? AND observed=?',
                                                  (strategy['id'], symbol, kind, close)).fetchone():
                            direction = side if config['model']=='trade_rule' else 'rise' if side == 'buy' else 'fall'
                            self.event(db,strategy['id'],symbol,kind,close,
                                dict(side=side,day=snapshot['day'],readings=readings.get(direction,{}),config=config,
                                     snapshot=snapshot,signal_as_of=close,provider_as_of=snapshot.get('as_of'),
                                     source=snapshot.get('source','yahoo'),summary=(signals.describe_trade(config['params'],side) if config['model']=='trade_rule' else signals.describe(config['params'],direction)),
                                     note='선택한 조건을 모두 충족하는 상태로 새로 바뀌었어요. 매매를 검토할 신호이며 실제 주문은 하지 않습니다.'),now)
                    # Keep unknown sides retryable, but deduplicate already emitted
                    # sides if late data causes a second evaluation of this day.
                    if buy is None or sell is None:
                        db.execute('UPDATE paper_positions SET status=? WHERE strategy_id=? AND symbol=?',
                                   (readings['reason'],strategy['id'],symbol))
                    else:
                        db.execute('UPDATE paper_positions SET last_day=?,status=? WHERE strategy_id=? AND symbol=?',
                                   (snapshot['day'],'매수·매도 조건 감시 중 · 같은 상태에서는 반복하지 않아요',strategy['id'],symbol))
                    continue
                held=Decimal(position['quantity'])>0
                split_buy=config['model']=='trade_rule' and config['params']['buy'].get('parts',1)>1 and Decimal(position['cash'])>0
                side='sell' if held and sell else 'buy' if (not held or split_buy) and buy else None
                pending=''
                status='가상으로 보유 중 · 팔 조건을 기다려요' if held else '살 조건을 기다리고 있어요'
                if config['model']=='trade_rule' and buy and sell:
                    for action in ('buy','sell'):
                        self.event(db,strategy['id'],symbol,'signal_'+action,close,dict(side=action,snapshot=snapshot,config=config,note='매수·매도 조건이 동시에 충족되어 가상 거래를 생략했어요.'),now)
                    db.execute('UPDATE paper_positions SET last_day=?,status=? WHERE strategy_id=? AND symbol=?',(snapshot['day'],'동시 신호 · 가상 거래 생략',strategy['id'],symbol))
                    continue
                required=buy if side=='buy' else sell if side=='sell' else sell if held else buy
                if required is None:
                    status=readings['reason']
                    db.execute('UPDATE paper_positions SET status=? WHERE strategy_id=? AND symbol=?',(status,strategy['id'],symbol))
                    continue
                if side:
                    details=dict(side=side,day=snapshot['day'],readings=readings,config=config,
                        snapshot=snapshot,signal_as_of=close,provider_as_of=snapshot.get('as_of'),
                        source=snapshot.get('source','yahoo'),note='장이 끝난 뒤 조건을 확인했어요. 다음에 확인한 가격으로 가상 매매를 기록해요.')
                    event_id=self.event(db,strategy['id'],symbol,'signal_'+side,close,details,now)
                    pending=json.dumps(dict(side=side,signal_id=event_id,observed=close,expires=expires))
                    status='다음에 확인한 가격으로 가상 '+('매수' if side=='buy' else '매도')+' 대기'
                db.execute('UPDATE paper_positions SET last_day=?,pending=?,status=? WHERE strategy_id=? AND symbol=?',
                    (snapshot['day'],pending,status,strategy['id'],symbol))

    def quote(self,symbol,quote,now=None):
        now=time.time() if now is None else now
        self.expire_pending(now)
        observed=quote.get('timestamp',0)
        received=quote.get('received_at',now)
        if not quote.get('eligible') or not 0 <= now-observed <= 1800 or not observed <= received <= now:
            return
        price=decimal(quote['price'],Decimal('0.00000001'),Decimal('1e12'))
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            for strategy in db.execute('SELECT * FROM paper_strategies WHERE '+ACTIVE).fetchall():
                p=db.execute('SELECT * FROM paper_positions WHERE strategy_id=? AND symbol=?',(strategy['id'],symbol)).fetchone()
                if not p or observed <= p['last_quote']:
                    continue
                config=json.loads(strategy['config'])
                cash,quantity,cost=map(Decimal,(p['cash'],p['quantity'],p['cost']))
                pending=json.loads(p['pending']) if p['pending'] else None
                status=p['status']
                if config['model']=='trade_rule' and observed>max(strategy['created'],config.get('effective_after',0)):
                    average=(cost/quantity if quantity else None) if config.get('simulate') else (Decimal(config['reference_average']) if config.get('reference_average') else None)
                    hit,reading=signals.return_match(config['params']['sell'],price,average)
                    key='return-band:'+str(strategy['id'])+':'+symbol
                    prior=db.execute('SELECT value FROM app_settings WHERE name=?',(key,)).fetchone()
                    if config['params']['sell']['returns']['enabled']:
                        self.monitor(db,strategy['id'],symbol,'returns',observed,now,sell=bool(hit and not (prior and prior['value']=='1')),reason='' if average else '가상 매수 후 평균 매수가를 계산해요.')
                    if hit and not (prior and prior['value']=='1') and not pending:
                        band=config['params']['sell']['returns'];currency=BY_SYMBOL[symbol]['currency']
                        profit=band['profit_enabled'] and price>=Decimal(reading['take_profit_price'])
                        percent=('+'+str(band['take_profit'])) if profit else ('−'+str(band['stop_loss']))
                        target=reading['take_profit_price' if profit else 'stop_loss_price']
                        summary=f"매수가 대비 {percent}% · 기준 가격 {target} {currency} · 확인 가격 {price} {currency}"
                        details=dict(side='sell',readings=reading,snapshot=dict(quote),signal_as_of=observed,
                                     summary=summary,source=quote.get('source','yahoo'),reason='return_band')
                        event_id=self.event(db,strategy['id'],symbol,'signal_sell',observed,details,now)
                        if config.get('simulate') and quantity>0:
                            zone=ZoneInfo('Asia/Seoul' if BY_SYMBOL[symbol]['region']=='KR' else 'America/New_York')
                            day=datetime.fromtimestamp(observed,zone).date().isoformat()
                            _,expires=session_bounds(symbol,day)
                            pending=dict(side='sell',signal_id=event_id,observed=observed,expires=expires)
                    db.execute('INSERT INTO app_settings(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',(key,'1' if hit else '0'))
                if pending and now>pending['expires']:
                    self.event(db,strategy['id'],symbol,'expired',observed,dict(signal_id=pending['signal_id'],note='다음 거래 세션 내 유효 시세를 받지 못해 가상 매매하지 않았습니다.'),now)
                    pending=None;status='거래할 가격을 받지 못했어요. 다음 조건을 기다려요.'
                if pending and observed>pending['observed']:
                    # Costs are excluded for all future virtual trades, including existing
                    # strategies. Previously recorded fills and cost bases stay intact.
                    side=pending['side'];execution=price
                    details=dict(side=side,signal_id=pending['signal_id'],signal_as_of=pending['observed'],
                        quote_price=str(price),execution_price=str(execution),quote_as_of=observed,received_at=received,
                        source=quote.get('source','yahoo'),fee_bps='0',slippage_bps='0',cost_model='none')
                    if config['model']=='trade_rule':
                        key='split-plan:'+str(strategy['id'])+':'+symbol
                        saved=db.execute('SELECT value FROM app_settings WHERE name=?',(key,)).fetchone()
                        plan=json.loads(saved['value']) if saved else {}
                        cash,quantity,cost,plan,filled,status,fill=execute_tranche(side,execution,cash,quantity,cost,config['params'],plan)
                        if filled:
                            details.update(fill,fee='0',summary=status)
                            self.event(db,strategy['id'],symbol,'fill_'+side,observed,details,now)
                            db.execute('INSERT INTO app_settings(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',(key,json.dumps(plan)))
                            if side=='buy':db.execute('DELETE FROM app_settings WHERE name=?',('return-band:'+str(strategy['id'])+':'+symbol,))
                    else:
                        if side=='buy' and quantity==0 and cash>0:
                            quantity=cash/execution;cost=cash
                            details.update(quantity=str(quantity),fee='0',cash_after='0')
                            cash=Decimal(0);status='가상으로 보유 중 · 팔 조건을 기다려요'
                            db.execute('DELETE FROM app_settings WHERE name=?',('return-band:'+str(strategy['id'])+':'+symbol,))
                        elif side=='sell' and quantity>0:
                            proceeds=quantity*execution
                            details.update(quantity=str(quantity),fee='0',realized_pnl=str(proceeds-cost),trade_return_pct=str((proceeds/cost-1)*100),cash_after=str(cash+proceeds))
                            cash+=proceeds;quantity=cost=Decimal(0);status='살 조건을 기다리고 있어요'
                        else:
                            raise ValueError('가상 포지션 상태가 일치하지 않습니다.')
                        self.event(db,strategy['id'],symbol,'fill_'+side,observed,details,now)
                    pending=None
                db.execute('UPDATE paper_positions SET cash=?,quantity=?,cost=?,last_price=?,last_quote=?,pending=?,status=? WHERE strategy_id=? AND symbol=?',
                    (str(cash),str(quantity),str(cost),str(price),observed,json.dumps(pending) if pending else '',status,strategy['id'],symbol))

    def state(self,strategy_id=None,before=None):
        if before is not None and (type(before) is not int or before<1 or before>=2**63):
            raise ValueError('상황 기록의 페이지를 확인하세요.')
        with closing(self.database.connect()) as db:
            history=[dict(r) for r in db.execute('SELECT id,created,stopped,active_slot,enabled,config FROM paper_strategies WHERE '+VISIBLE+' ORDER BY id DESC LIMIT 20')]
            trash=[]
            for row in db.execute("SELECT s.id,s.config,t.value FROM paper_strategies s JOIN app_settings t ON t.name='paper-trash:' || CAST(s.id AS TEXT) ORDER BY s.id DESC LIMIT 100"):
                config=json.loads(row['config']);trash.append(dict(id=row['id'],name=config.get('name') or MODELS[config['model']],simulate=not is_alert_rule(config),deleted_at=json.loads(row['value'])['deleted_at']))
            active=[dict(r) for r in db.execute('SELECT * FROM paper_strategies WHERE '+ACTIVE+' ORDER BY id DESC')]
            all_positions=[dict(r) for r in db.execute('SELECT p.* FROM paper_positions p JOIN paper_strategies s ON s.id=p.strategy_id WHERE (s.enabled=1 OR s.active_slot=1)')]
            if strategy_id is not None and (type(strategy_id) is not int or strategy_id<1):
                raise ValueError('가상 투자 기록을 선택하세요.')
            strategy=(db.execute('SELECT * FROM paper_strategies WHERE id=? AND '+VISIBLE,(strategy_id,)).fetchone() if strategy_id else
                      db.execute('SELECT * FROM paper_strategies WHERE '+VISIBLE+' ORDER BY CASE WHEN '+ACTIVE+' THEN 0 ELSE 1 END,id DESC LIMIT 1').fetchone())
            if not strategy:
                if strategy_id:
                    raise ValueError('이 계정의 가상 투자 기록이 아닙니다.')
                return dict(strategy=None,trash=trash,history=[],active=[],active_count=0,max_active=MAX_STRATEGIES,active_rule_count=0,active_simulation_count=0,templates=self.templates(),template_trash=self.template_trash())
            positions=[dict(r) for r in db.execute('SELECT * FROM paper_positions WHERE strategy_id=?',(strategy['id'],))]
            events=[dict(r) for r in db.execute('SELECT * FROM paper_events WHERE strategy_id=?'+(' AND id<?' if before else '')+' ORDER BY id DESC LIMIT 101',
                (strategy['id'],before) if before else (strategy['id'],))]
            for p in positions:
                record=db.execute('SELECT value FROM app_settings WHERE name=?',('rule-monitor:'+str(strategy['id'])+':'+p['symbol'],)).fetchone()
                p['monitor']=json.loads(record['value']) if record else {}
            total=db.execute('SELECT count(*) FROM paper_events WHERE strategy_id=?',(strategy['id'],)).fetchone()[0]
            progress={row['kind']:row['count'] for row in db.execute(
                'SELECT kind,count(*) AS count FROM paper_events WHERE strategy_id=? GROUP BY kind',(strategy['id'],))}
        positions,groups=value_positions(positions)
        for item in active:
            _,item['currencies']=value_positions([p for p in all_positions if p['strategy_id']==item['id']])
            item['symbols']=[p['symbol'] for p in all_positions if p['strategy_id']==item['id']]
            pack_strategy(item)
        more=len(events)>100
        events=events[:100]
        for r in events:
            r['details']=json.loads(r['details'])
        strategy=pack_strategy(dict(strategy))
        with closing(self.database.connect()) as db:
            for h in history:
                h['symbols']=[r[0] for r in db.execute('SELECT symbol FROM paper_positions WHERE strategy_id=? ORDER BY symbol',(h['id'],))]
                pack_strategy(h)
        return dict(strategy=strategy,trash=trash,positions=positions,events=events,event_total=total,next_before=events[-1]['id'] if more else None,
            currencies=groups,history=history,active=active,active_count=len(active),max_active=MAX_STRATEGIES,progress=progress,
            linked_simulations=[dict(id=r['id'],name=r['config'].get('name',''),revision=r['config'].get('revision',0)) for r in active if r['config'].get('simulate') and r['config'].get('source_rule_id')==strategy['id']],
            active_rule_count=sum(is_alert_rule(r['config']) for r in active),active_simulation_count=sum(not is_alert_rule(r['config']) for r in active),templates=self.templates(),template_trash=self.template_trash())

    def notifications(self,now=None):
        now=time.time() if now is None else now
        with closing(self.database.connect()) as db:
            return [dict(r) for r in db.execute("SELECT e.*,s.config AS strategy_config FROM paper_events e JOIN paper_strategies s ON s.id=e.strategy_id WHERE e.kind IN ('signal_buy','signal_sell','fill_buy','fill_sell') AND NOT EXISTS (SELECT 1 FROM app_settings t WHERE t.name='paper-trash:' || CAST(s.id AS TEXT)) AND e.created>=? AND e.created<=? ORDER BY e.id",(now-900,now))]
