"""Server-only, signed Google Sheets mirror of minimal account usage totals.

PostgreSQL/SQLite remains authoritative. A failed mirror never affects rule,
push or feedback writes. Snapshots replace only the dedicated mirror tab.
"""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
import os
import re
import time
from urllib.request import Request, urlopen

KST = timezone(timedelta(hours=9))
HEADERS = ['앱 아이디', '앱 실행 횟수', '최근 실행(KST)', '평가 수', '좋아요',
           '보통이에요', '별로예요', '최근 평가', '최근 평가(KST)', '실행 집계 시작(KST)', '동기화(KST)']
RATINGS = dict(good='좋아요', neutral='보통이에요', poor='별로예요')


def stamp(value):
    return datetime.fromtimestamp(value, KST).strftime('%Y-%m-%d %H:%M:%S') if value else ''


class SheetsSync:
    def __init__(self, accounts, portfolio, endpoint=None, secret=None):
        self.accounts, self.portfolio = accounts, portfolio
        self.endpoint = os.getenv('SHEETS_SYNC_URL', '') if endpoint is None else endpoint
        self.secret = os.getenv('SHEETS_SYNC_SECRET', '') if secret is None else secret
        self.started = accounts.setting('app-open-tracking-started', create=time.time)
        self.next_sync = 0
        self.enabled = bool(re.fullmatch(r'https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec', self.endpoint)
                            and len(self.secret) >= 32)

    def snapshot(self):
        now = time.time()
        # Account IDs are internal join keys only; credentials are never selected.
        with closing(self.accounts.connect()) as db:
            users = [dict(row) for row in db.execute(
                'SELECT users.id,users.username,count(app_opens.id) AS opens,max(app_opens.created) AS last_open '
                'FROM users LEFT JOIN app_opens ON users.id=app_opens.user_id '
                'GROUP BY users.id,users.username ORDER BY users.id')]
        if len(users) > 10000:
            raise ValueError('Sheets account limit exceeded')
        rows = []
        for user in users:
            # The account-scoped database adapter prevents cross-account joins.
            with closing(self.portfolio(user['id']).database.connect()) as db:
                counts = {r['rating']: r['n'] for r in db.execute(
                    'SELECT rating,count(*) AS n FROM (SELECT rating FROM rule_feedback UNION ALL '
                    'SELECT rating FROM rule_preview_feedback) AS feedback GROUP BY rating')}
                latest = db.execute('SELECT rating,created FROM (SELECT id,rating,created FROM rule_feedback UNION ALL '
                                    'SELECT id,rating,created FROM rule_preview_feedback) AS feedback '
                                    'ORDER BY created DESC,id DESC LIMIT 1').fetchone()
            rows.append([user['username'], user['opens'], stamp(user['last_open']), sum(counts.values()),
                         counts.get('good',0), counts.get('neutral',0), counts.get('poor',0),
                         RATINGS[latest['rating']] if latest else '', stamp(latest['created']) if latest else '',
                         stamp(self.started), stamp(now)])
        return dict(version=1, generated_at=now, headers=HEADERS, rows=rows)

    def cycle(self):
        if not self.enabled or time.monotonic() < self.next_sync:
            return
        snapshot = self.snapshot()
        payload = json.dumps(snapshot, ensure_ascii=False, separators=(',', ':'))
        if len(payload.encode('utf-8')) > 2_000_000:
            raise ValueError('Sheets payload limit exceeded')
        signature = hmac.new(self.secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        body = json.dumps(dict(payload=payload, signature=signature), ensure_ascii=False).encode()
        request = Request(self.endpoint, data=body, headers={'Content-Type':'application/json'}, method='POST')
        with urlopen(request, timeout=25) as response:
            result = json.loads(response.read(4096))
        if result.get('ok') is not True:
            raise ValueError('Sheets mirror rejected snapshot')
        self.accounts.save_setting('sheets-sync-status', dict(last_success=time.time(), accounts=len(snapshot['rows'])))
        self.next_sync = time.monotonic()+300
