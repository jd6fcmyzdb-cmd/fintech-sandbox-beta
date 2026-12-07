"""Account-private product feedback at rule registration and preview entry."""
from contextlib import closing
import time
from uuid import UUID
from catalog import supported_symbol
from paper import VISIBLE


class Feedback:
    def __init__(self,database):
        self.database=database
        with closing(database.connect()) as db,db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS rule_feedback (
                    id TEXT PRIMARY KEY, rule_id INTEGER NOT NULL REFERENCES paper_strategies(id),
                    symbol TEXT NOT NULL, rating TEXT NOT NULL,
                    feature_request TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rule_preview_feedback (
                    id TEXT PRIMARY KEY, symbol TEXT NOT NULL, rating TEXT NOT NULL,
                    feature_request TEXT NOT NULL, created REAL NOT NULL
                );
            ''')

    def save(self,data):
        key=data.get('id');rule=data.get('rule_id');rating=data.get('rating');feature=data.get('feature_request','')
        if not isinstance(key,str):raise ValueError('설문을 다시 열어 주세요.')
        try:
            if str(UUID(key))!=key:raise ValueError()
        except (ValueError,AttributeError):raise ValueError('설문을 다시 열어 주세요.') from None
        preview=rule is None and data.get('context')=='rule_preview'
        if not preview and (type(rule) is not int or not 0<rule<2**63):raise ValueError('평가할 룰을 확인하세요.')
        if rating not in ('poor','neutral','good'):raise ValueError('만족도를 선택해 주세요.')
        if not isinstance(feature,str) or len(feature)>1000 or '\x00' in feature:raise ValueError('원하는 기능은 1,000자 이내로 적어 주세요.')
        symbol=supported_symbol(data.get('symbol'));feature=feature.strip()
        with closing(self.database.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            if preview:
                if not db.execute('SELECT 1 FROM holdings WHERE symbol=?',(symbol,)).fetchone():
                    raise ValueError('내 계정에 등록된 종목만 평가할 수 있어요.')
                previous=db.execute('SELECT symbol,rating,feature_request FROM rule_preview_feedback WHERE id=?',(key,)).fetchone()
                if previous:
                    if tuple(previous)!=(symbol,rating,feature):raise ValueError('이미 제출한 설문입니다.')
                    return dict(id=key,saved=True)
                db.execute('INSERT INTO rule_preview_feedback(id,symbol,rating,feature_request,created) VALUES(?,?,?,?,?)',
                           (key,symbol,rating,feature,time.time()))
                return dict(id=key,saved=True)
            if not db.execute('SELECT 1 FROM paper_strategies WHERE id=? AND '+VISIBLE,(rule,)).fetchone():
                raise ValueError('내 계정에 등록된 룰만 평가할 수 있어요.')
            if not db.execute('SELECT 1 FROM paper_positions WHERE strategy_id=? AND symbol=?',(rule,symbol)).fetchone():
                raise ValueError('이 룰에 등록한 종목을 확인하세요.')
            previous=db.execute('SELECT rule_id,symbol,rating,feature_request FROM rule_feedback WHERE id=?',(key,)).fetchone()
            if previous:
                if tuple(previous)!=(rule,symbol,rating,feature):raise ValueError('이미 제출한 설문입니다. 새 테스트에서 다시 평가해 주세요.')
                return dict(id=key,saved=True)
            db.execute('INSERT INTO rule_feedback(id,rule_id,symbol,rating,feature_request,created) VALUES(?,?,?,?,?,?)',
                       (key,rule,symbol,rating,feature,time.time()))
        return dict(id=key,saved=True)
