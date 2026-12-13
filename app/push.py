from base64 import urlsafe_b64decode, urlsafe_b64encode
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import threading
import tempfile
import time
import secrets
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


# Chromium also issues subscriptions on its Google staging push service.
PUSH_HOSTS = {'fcm.googleapis.com', 'jmt17.google.com', 'updates.push.services.mozilla.com', 'web.push.apple.com'}


def valid_subject(subject):
    if re.fullmatch(r'mailto:[^\s@]+@[^\s@]+', subject):
        return True
    url = urlsplit(subject)
    return url.scheme == 'https' and bool(url.hostname) and not url.username and not url.password


def new_configuration(subject):
    from cryptography.hazmat.primitives.asymmetric import ec
    if not valid_subject(subject):
        raise ValueError('푸시 발송자의 연락 주소를 확인하세요.')
    private = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return dict(private_key=urlsafe_b64encode(private.to_bytes(32, 'big')).rstrip(b'=').decode(),
                subject=subject)


def create_configuration(path, subject):
    settings = new_configuration(subject)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        json.dump(settings, file)
    try:
        os.chmod(temporary, 0o600)
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
    finally:
        temporary.unlink(missing_ok=True)


def validate_subscription(data):
    if not isinstance(data, dict):
        raise ValueError('알림 구독 정보를 확인하세요.')
    endpoint = data.get('endpoint', '')
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        raise ValueError('알림 서버 주소를 확인하세요.')
    url = urlsplit(endpoint)
    if (url.scheme != 'https' or url.hostname not in PUSH_HOSTS or url.port not in (None, 443)
            or url.username or url.password or url.fragment or not url.path or url.path == '/'):
        raise ValueError('지원하지 않는 알림 서버입니다.')
    keys = data.get('keys', {})
    if not isinstance(keys, dict):
        raise ValueError('알림 암호화 키를 확인하세요.')
    for name, size in [('p256dh', 65), ('auth', 16)]:
        value = keys.get(name, '')
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{20,100}={0,2}', value):
            raise ValueError('알림 암호화 키를 확인하세요.')
        try:
            decoded = urlsafe_b64decode(value + '=' * (-len(value) % 4))
        except ValueError:
            raise ValueError('알림 암호화 키를 확인하세요.') from None
        if len(decoded) != size or (name == 'p256dh' and decoded[0] != 4):
            raise ValueError('알림 암호화 키를 확인하세요.')
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), urlsafe_b64decode(keys['p256dh'] + '==='))
    except ValueError:
        raise ValueError('알림 공개키를 확인하세요.') from None
    return dict(endpoint=endpoint, keys={name: keys[name] for name in ('p256dh', 'auth')})


KST = ZoneInfo('Asia/Seoul')


def _kst_text(stamp):
    return datetime.fromtimestamp(stamp, KST).strftime('%m/%d %H:%M KST')

QUIET_DEFAULT = dict(enabled=False, start='23:00', end='07:00', weekends=False)
# Only condition/signal alerts wait for the user's quiet hours. Connection tests and
# login-expiry notices are time-critical or explicitly requested, so they never wait.
DEFERRABLE_KINDS = frozenset(('rule', 'paper', 'research'))


def _clock(value):
    if type(value) is not str or len(value) != 5 or value[2] != ':' or not (value[:2] + value[3:]).isdigit():
        raise ValueError('방해금지 시간은 HH:MM 형식으로 입력하세요.')
    hour, minute = int(value[:2]), int(value[3:])
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError('방해금지 시간은 00:00~23:59 사이여야 해요.')
    return hour * 60 + minute


def _clock_text(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def quiet_release(settings, stamp):
    """First moment at or after `stamp` that is outside the user's quiet window (KST)."""
    if not settings or not settings['enabled']:
        return stamp
    start, end = settings['start_min'], settings['end_min']
    local = datetime.fromtimestamp(stamp, KST)
    for _ in range(10):
        minute = local.hour * 60 + local.minute
        if settings['weekends'] and local.weekday() >= 5:
            local = (local + timedelta(days=7 - local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            continue
        wraps = start > end
        inside = (minute >= start or minute < end) if wraps else (start <= minute < end)
        if not inside:
            break
        target = local.replace(hour=end // 60, minute=end % 60, second=0, microsecond=0)
        if target <= local:
            target += timedelta(days=1)
        local = target
    return local.timestamp()


class Push:
    def __init__(self, accounts, auto_subject=''):
        self.accounts = accounts
        self.lock = threading.Lock()
        self.private_key = os.getenv('VAPID_PRIVATE_KEY', '').strip()
        self.contact = os.getenv('VAPID_SUBJECT', '').strip()
        config = accounts.directory / 'push-config.json'
        if accounts.database.remote and not self.private_key:
            settings = accounts.setting('web-push',
                                        (lambda: new_configuration(self.contact or auto_subject))
                                        if auto_subject else None)
            if settings:
                self.private_key, self.contact = settings['private_key'], settings['subject']
        if not accounts.database.remote and auto_subject and not self.private_key and not config.exists():
            create_configuration(config, self.contact or auto_subject)
        if not accounts.database.remote and not self.private_key and config.is_file():
            settings = json.loads(config.read_text(encoding='utf-8'))
            self.private_key = settings['private_key']
            self.contact = settings['subject']
        self.public_key = ''
        if self.private_key:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            from py_vapid import Vapid
            try:
                vapid = Vapid.from_string(self.private_key)
                key = vapid.public_key
                if not isinstance(key.curve, ec.SECP256R1) or not valid_subject(self.contact):
                    raise ValueError
                raw = key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
                self.public_key = urlsafe_b64encode(raw).rstrip(b'=').decode()
            except (ValueError, TypeError):
                raise ValueError('VAPID_PRIVATE_KEY와 VAPID_SUBJECT(연락 주소)를 확인하세요.') from None
        with closing(accounts.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS push_subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    session_digest BLOB NOT NULL REFERENCES sessions(digest) ON DELETE CASCADE,
                    endpoint TEXT NOT NULL UNIQUE, subscription TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS push_jobs (
                    id INTEGER PRIMARY KEY,
                    subscription_id INTEGER NOT NULL REFERENCES push_subscriptions(id) ON DELETE CASCADE,
                    alert_id INTEGER NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL,
                    expires REAL NOT NULL DEFAULT 0,
                    UNIQUE(subscription_id, alert_id)
                );
                CREATE INDEX IF NOT EXISTS push_jobs_due ON push_jobs(status,due);
                CREATE TABLE IF NOT EXISTS push_quiet (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id),
                    enabled INTEGER NOT NULL DEFAULT 0, start_min INTEGER NOT NULL DEFAULT 1380,
                    end_min INTEGER NOT NULL DEFAULT 420, weekends INTEGER NOT NULL DEFAULT 0,
                    updated REAL NOT NULL DEFAULT 0
                );
            """)
            if 'expires' not in db.columns('push_jobs'):
                db.execute('ALTER TABLE push_jobs ADD COLUMN expires REAL NOT NULL DEFAULT 0')
            if 'confirmed_at' not in db.columns('push_jobs'):
                db.execute('ALTER TABLE push_jobs ADD COLUMN confirmed_at REAL NOT NULL DEFAULT 0')
            for name, definition in [('active', 'INTEGER NOT NULL DEFAULT 1'),
                                     ('last_error', "TEXT NOT NULL DEFAULT ''"),
                                     ('last_success', 'REAL NOT NULL DEFAULT 0')]:
                if name not in db.columns('push_subscriptions'):
                    db.execute('ALTER TABLE push_subscriptions ADD COLUMN ' + name + ' ' + definition)
            if 'lease_token' not in db.columns('push_jobs'):
                db.execute("ALTER TABLE push_jobs ADD COLUMN lease_token TEXT NOT NULL DEFAULT ''")

    @property
    def enabled(self):
        return bool(self.public_key)

    def register(self, user_id, token, data, *, automatic=False):
        if not self.enabled:
            raise ValueError('서버의 푸시 알림 설정이 필요합니다.')
        subscription = validate_subscription(data)
        digest = sha256(token.encode()).digest()
        with closing(self.accounts.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            session = db.execute('SELECT 1 FROM sessions WHERE digest=? AND user_id=? AND expires>?',
                                 (digest, user_id, time.time())).fetchone()
            if not session:
                raise ValueError('다시 로그인해 주세요.')
            old = db.execute('SELECT * FROM push_subscriptions WHERE endpoint=?', (subscription['endpoint'],)).fetchone()
            if old and old['user_id'] == user_id:
                if not automatic and not old['active'] and db.execute('SELECT count(*) FROM push_subscriptions WHERE user_id=? AND active=1', (user_id,)).fetchone()[0] >= 5:
                    raise ValueError('푸시 기기는 계정당 최대 5개입니다.')
                # Refresh a login without losing queued jobs or replaying old alerts.
                # A silently observed expired endpoint must not be reactivated.
                db.execute('UPDATE push_subscriptions SET subscription=?,session_digest=?,active=?,last_error=? WHERE id=?',
                           (json.dumps(subscription), digest, old['active'] if automatic else 1,
                            old['last_error'] if automatic else '', old['id']))
                return
            if automatic and old:
                return  # Account switches require the explicit connect button.
            if db.execute('SELECT count(*) FROM push_subscriptions WHERE user_id=? AND active=1', (user_id,)).fetchone()[0] >= 5:
                raise ValueError('푸시 기기는 계정당 최대 5개입니다.')
            db.execute('DELETE FROM push_subscriptions WHERE endpoint=?', (subscription['endpoint'],))
            db.execute('INSERT INTO push_subscriptions(user_id,session_digest,endpoint,subscription,created) VALUES(?,?,?,?,?)',
                       (user_id, digest, subscription['endpoint'], json.dumps(subscription), time.time()))

    def remove(self, user_id, endpoint):
        with closing(self.accounts.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE push_subscriptions SET active=0,last_error='disabled' WHERE user_id=? AND endpoint=?", (user_id, endpoint))
            db.execute("UPDATE push_jobs SET status='failed' WHERE status IN ('pending','sending') AND subscription_id IN "
                       '(SELECT id FROM push_subscriptions WHERE user_id=? AND endpoint=?)', (user_id, endpoint))

    def state(self, user_id, token):
        with closing(self.accounts.connect()) as db:
            connections = db.execute('SELECT active,last_error,last_success FROM push_subscriptions '
                                     'WHERE user_id=? AND session_digest=?',
                                     (user_id, sha256(token.encode()).digest())).fetchall()
            subscribed = any(row['active'] for row in connections)
            counts = dict(db.execute("""
                SELECT j.status,count(*) FROM push_jobs j JOIN push_subscriptions p ON p.id=j.subscription_id
                WHERE p.user_id=? GROUP BY j.status
            """, (user_id,)))
            test = db.execute("""
                SELECT j.id,j.status,j.attempts,j.confirmed_at,j.payload FROM push_jobs j
                JOIN push_subscriptions p ON p.id=j.subscription_id
                WHERE p.user_id=? AND p.session_digest=? AND j.alert_id<0
                ORDER BY j.id DESC LIMIT 1
            """, (user_id, sha256(token.encode()).digest())).fetchone()
        last_test = dict(test) if test else None
        if last_test:
            last_test['requested_at'] = json.loads(last_test.pop('payload')).get('created')
        quiet = self.quiet(user_id)
        quiet.pop('start_min'), quiet.pop('end_min')
        return dict(enabled=self.enabled, public_key=self.public_key, subscribed=bool(subscribed), jobs=counts, quiet=quiet,
                    recovery_required=not subscribed and any(row['last_error'] == 'expired' for row in connections),
                    last_error=next((row['last_error'] for row in connections if row['last_error'] and (row['active'] or not subscribed)), ''),
                    last_success=max((row['last_success'] for row in connections), default=0), last_test=last_test)

    def quiet(self, user_id, data=None):
        """Read or save this account's quiet hours. Alerts are delayed, never dropped."""
        with closing(self.accounts.connect()) as db, db:
            if data is not None:
                if set(data) != {'enabled', 'start', 'end', 'weekends'} or type(data['enabled']) is not bool or type(data['weekends']) is not bool:
                    raise ValueError('방해금지 설정을 확인해 주세요.')
                start, end = _clock(data['start']), _clock(data['end'])
                if data['enabled'] and start == end:
                    raise ValueError('시작과 종료 시각이 같으면 하루 종일 막혀요. 시각을 다르게 입력해 주세요.')
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT INTO push_quiet(user_id,enabled,start_min,end_min,weekends,updated) VALUES(?,?,?,?,?,?) '
                           'ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,start_min=excluded.start_min,'
                           'end_min=excluded.end_min,weekends=excluded.weekends,updated=excluded.updated',
                           (user_id, int(data['enabled']), start, end, int(data['weekends']), time.time()))
            row = db.execute('SELECT enabled,start_min,end_min,weekends FROM push_quiet WHERE user_id=?', (user_id,)).fetchone()
            if data is not None:
                # Re-time waiting alerts so a changed or disabled quiet window takes effect at once.
                now, settings = time.time(), self._quiet_row(row)
                waiting = db.execute("SELECT j.id,j.due,j.expires,j.payload FROM push_jobs j JOIN push_subscriptions p ON p.id=j.subscription_id "
                                     "WHERE p.user_id=? AND j.status='pending' AND j.due>?", (user_id, now)).fetchall()
                for job in waiting:
                    if json.loads(job['payload']).get('kind') in DEFERRABLE_KINDS:
                        release = quiet_release(settings, now)
                        db.execute('UPDATE push_jobs SET due=?,expires=? WHERE id=?', (release, max(job['expires'], release + 900), job['id']))
        return self._quiet_row(row)

    @staticmethod
    def _quiet_row(row):
        if not row:
            return dict(QUIET_DEFAULT, start_min=_clock(QUIET_DEFAULT['start']), end_min=_clock(QUIET_DEFAULT['end']))
        return dict(enabled=bool(row[0]), start=_clock_text(row[1]), end=_clock_text(row[2]), weekends=bool(row[3]),
                    start_min=row[1], end_min=row[2])

    def alert_states(self, user_id, alert_ids, *, include_tests=False):
        ids = [value for value in alert_ids[:100] if type(value) is int and (0 < value < 2**63 or include_tests and -2**63 < value < 0)]
        if not ids:
            return {}
        with closing(self.accounts.connect()) as db:
            rows = db.execute('SELECT j.alert_id,j.status,count(*) AS count FROM push_jobs j '
                              'JOIN push_subscriptions p ON p.id=j.subscription_id WHERE p.user_id=? '
                              'AND j.alert_id IN (' + ','.join('?' for _ in ids) + ') '
                              'GROUP BY j.alert_id,j.status', (user_id, *ids)).fetchall()
        result = {}
        for row in rows:
            result.setdefault(str(row['alert_id']), {})[row['status']] = row['count']
        return result

    def queue(self, user, alert_id, created, title, body, *, session_digest=None, expires=None, kind='rule', url='/#alerts'):
        if not self.enabled:
            return 0
        now = time.time()
        due, deferred = now, False
        if kind in DEFERRABLE_KINDS:
            release = quiet_release(self._quiet_row(self._quiet_lookup(user['id'])), now)
            if release > now + 1:
                due, deferred = release, True
                body += '\n방해금지 시간이라 ' + _kst_text(now) + '에 확인한 알림을 지금 전달해요. 확인 시각은 위 기록을 기준으로 봐 주세요.'
        payload = json.dumps(dict(account=user['username'], title=title, body=body,
                                  created=created, kind=kind, url=url,
                                  tag=f"{kind}-{user['id']}-{alert_id}"), ensure_ascii=False)
        with closing(self.accounts.connect()) as db, db:
            if kind=='research':
                db.execute('BEGIN IMMEDIATE')
                preference=db.execute('SELECT enabled FROM research_preferences WHERE user_id=?',(user['id'],)).fetchone()
                if not preference or not preference[0]:return 0
            deadline = min(due + 900, created + 259200) if deferred else (min(expires,created+86400) if expires is not None else created+900)
            cursor = db.execute("""
                INSERT INTO push_jobs(subscription_id,alert_id,payload,due,expires)
                SELECT p.id,?,?,?,? FROM push_subscriptions p JOIN sessions s ON p.session_digest=s.digest
                WHERE p.user_id=? AND p.active=1 AND p.created<=? AND s.expires>?
                AND (?=0 OR p.session_digest=?)
                ON CONFLICT(subscription_id,alert_id) DO NOTHING
                RETURNING id
            """, (alert_id, payload, due, deadline,
                  user['id'], created, time.time(), int(session_digest is not None), session_digest))
            return len(cursor.fetchall())

    def _quiet_lookup(self, user_id):
        with closing(self.accounts.connect()) as db:
            return db.execute('SELECT enabled,start_min,end_min,weekends FROM push_quiet WHERE user_id=?', (user_id,)).fetchone()

    def cancel_paper_events(self,user_id,event_ids):
        with closing(self.accounts.connect()) as db,db:
            for offset in range(0,len(event_ids),100):
                ids=[1_000_000_000_000+e for e in event_ids[offset:offset+100]]
                if ids:db.execute("UPDATE push_jobs SET status='cancelled' WHERE status IN ('pending','sending') AND subscription_id IN (SELECT id FROM push_subscriptions WHERE user_id=?) AND alert_id IN ("+','.join('?' for _ in ids)+')',(user_id,*ids))

    def confirm_test(self, user_id, token, job_id):
        with closing(self.accounts.connect()) as db, db:
            row = db.execute("SELECT j.id FROM push_jobs j JOIN push_subscriptions p ON p.id=j.subscription_id "
                             "WHERE j.id=? AND j.alert_id<0 AND j.status='accepted' AND p.user_id=? AND p.session_digest=?",
                             (job_id,user_id,sha256(token.encode()).digest())).fetchone()
            if not row:
                raise ValueError('이 기기에서 발송 접수된 테스트 알림을 먼저 확인해 주세요.')
            db.execute('UPDATE push_jobs SET confirmed_at=? WHERE id=?', (time.time(),row['id']))

    def send(self, subscription, payload):
        from pywebpush import webpush, WebPushException
        from requests import Session, RequestException

        class NoRedirectSession(Session):
            def request(self, method, url, **kwargs):
                kwargs['allow_redirects'] = False
                return super().request(method, url, **kwargs)

        try:
            validate_subscription(subscription)
            with NoRedirectSession() as session:
                session.trust_env = False
                ttl = 86400 if json.loads(payload).get('kind') == 'weekly' else 300
                response = webpush(subscription, data=payload, vapid_private_key=self.private_key,
                                   vapid_claims={'sub': self.contact}, timeout=10, ttl=ttl,
                                   requests_session=session)
                code = response.status_code
        except WebPushException as error:
            code = error.response.status_code if error.response is not None else 503
        except (RequestException, OSError, ValueError):
            code = 503
        if code in (404, 410):
            return 'expired'
        if 200 <= code < 300:
            return 'accepted'
        return 'pending' if code == 429 or code >= 500 else 'failed'

    def deliver(self):
        if not self.enabled or not self.lock.acquire(blocking=False):
            return
        try:
            for _ in range(10):
                with closing(self.accounts.connect()) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    db.execute("UPDATE push_subscriptions SET last_error='delivery_failed' WHERE active=1 AND id IN "
                               "(SELECT subscription_id FROM push_jobs WHERE status IN ('pending','sending') "
                               "AND (expires<=? OR (attempts>=5 AND due<=?)))", (time.time(), time.time()))
                    db.execute("UPDATE push_jobs SET status='failed' WHERE status IN ('pending','sending') "
                               "AND (expires<=? OR (attempts>=5 AND due<=?))", (time.time(), time.time()))
                    job = db.execute("""
                        SELECT j.*,p.subscription FROM push_jobs j
                        JOIN push_subscriptions p ON p.id=j.subscription_id
                        JOIN sessions s ON s.digest=p.session_digest
                        WHERE j.status IN ('pending','sending') AND j.due<=? AND s.expires>? AND p.active=1
                        ORDER BY j.id LIMIT 1
                    """, (time.time(), time.time())).fetchone()
                    if not job:
                        break
                    lease = secrets.token_hex(16)
                    db.execute("UPDATE push_jobs SET status='sending',attempts=attempts+1,due=?,lease_token=? WHERE id=?",
                               (time.time() + 60, lease, job['id']))
                status = self.send(json.loads(job['subscription']), job['payload'])
                with closing(self.accounts.connect()) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    owned = db.execute("SELECT 1 FROM push_jobs WHERE id=? AND status='sending' AND lease_token=?",
                                       (job['id'], lease)).fetchone()
                    if not owned:
                        continue
                    if status == 'expired':
                        db.execute("UPDATE push_subscriptions SET active=0,last_error='expired' WHERE id=?", (job['subscription_id'],))
                        db.execute("UPDATE push_jobs SET status='failed' WHERE subscription_id=? AND status IN ('pending','sending')",
                                   (job['subscription_id'],))
                    else:
                        if status == 'pending' and job['attempts'] >= 4:
                            status = 'failed'
                        db.execute('UPDATE push_jobs SET status=?,due=? WHERE id=?',
                                   (status, time.time() + 30 * 2 ** job['attempts'], job['id']))
                        db.execute('UPDATE push_subscriptions SET last_error=?,last_success=CASE WHEN ?=? THEN ? ELSE last_success END WHERE id=?',
                                   ('' if status == 'accepted' else 'retrying' if status == 'pending' else 'delivery_failed',
                                    status, 'accepted', time.time(), job['subscription_id']))
        finally:
            self.lock.release()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Create a private local Web Push configuration.')
    parser.add_argument('--subject', required=True, help='Operator contact, e.g. mailto:you@example.com')
    parser.add_argument('--directory', default=str(Path(__file__).resolve().parent / 'data'))
    args = parser.parse_args()
    if not valid_subject(args.subject):
        parser.error('Supply a mailto: or HTTPS operator contact.')
    directory = Path(args.directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'push-config.json'
    if path.exists():
        parser.error('Configuration already exists; it was not replaced.')
    create_configuration(path, args.subject)
    print('Created local Push configuration. Keep this file private:', path)
