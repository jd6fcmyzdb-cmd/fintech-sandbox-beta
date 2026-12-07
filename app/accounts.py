"""Local accounts and expiring sessions for the classroom beta."""
from contextlib import closing
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
from pathlib import Path
import re
import secrets
import time
import json
from uuid import UUID
from database import Database, INTEGRITY_ERRORS

SESSION_SECONDS = 7 * 24 * 60 * 60


def password_hash(password, salt):
    return pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 600_000)


class Accounts:
    def __init__(self, directory, database_url=''):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.database = Database(self.directory / 'accounts.sqlite3', 'fintech_accounts', database_url)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                    salt BLOB NOT NULL, password_hash BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    digest BLOB PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                    expires INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_settings (
                    name TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_opens (
                    id TEXT NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id),
                    created REAL NOT NULL, PRIMARY KEY(user_id,id)
                );
            """)

    def connect(self):
        return self.database.connect()

    def setting(self, name, create=None):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT value FROM app_settings WHERE name=?', (name,)).fetchone()
            if row:
                return json.loads(row['value'])
            if create is not None:
                value = create()
                db.execute('INSERT INTO app_settings(name,value) VALUES(?,?)', (name, json.dumps(value)))
                return value
        return None

    def authenticate(self, username, password, signup=False):
        if not isinstance(username, str) or not isinstance(password, str):
            raise ValueError('아이디와 비밀번호를 입력하세요.')
        username = username.strip().lower()
        if not re.fullmatch(r'[a-z0-9_]{3,24}', username) or not 8 <= len(password) <= 128:
            raise ValueError('아이디는 영문·숫자·밑줄 3~24자, 비밀번호는 8~128자로 입력하세요.')
        with closing(self.connect()) as db, db:
            if signup:
                salt = secrets.token_bytes(16)
                try:
                    user_id = db.execute('INSERT INTO users(username,salt,password_hash) VALUES(?,?,?) RETURNING id',
                                         (username, salt, password_hash(password, salt))).fetchone()[0]
                except INTEGRITY_ERRORS:
                    raise ValueError('이미 사용 중인 아이디입니다.') from None
            else:
                row = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
                digest = password_hash(password, row['salt'] if row else bytes(16))
                if not row or not compare_digest(digest, row['password_hash']):
                    return None
                user_id = row['id']
            token = secrets.token_urlsafe(32)
            db.execute('DELETE FROM sessions WHERE expires<=?', (int(time.time()),))
            db.execute('INSERT INTO sessions VALUES(?,?,?)',
                       (sha256(token.encode()).digest(), user_id, int(time.time()) + SESSION_SECONDS))
        return username, token

    def session(self, token):
        with closing(self.connect()) as db:
            return db.execute('SELECT users.id, users.username, sessions.expires FROM sessions JOIN users ON users.id=sessions.user_id '
                              'WHERE digest=? AND expires>?', (sha256(token.encode()).digest(), int(time.time()))).fetchone()

    def renew(self, token):
        now = int(time.time())
        with closing(self.connect()) as db, db:
            row = db.execute('UPDATE sessions SET expires=? WHERE digest=? AND expires>? RETURNING expires',
                             (now + SESSION_SECONDS, sha256(token.encode()).digest(), now)).fetchone()
        if not row:
            raise ValueError('로그인이 만료됐습니다. 다시 로그인해 주세요.')
        return row['expires']

    def save_setting(self, name, value):
        with closing(self.connect()) as db, db:
            db.execute('INSERT INTO app_settings(name,value) VALUES(?,?) '
                       'ON CONFLICT(name) DO UPDATE SET value=excluded.value', (name, json.dumps(value, ensure_ascii=False)))

    def logout(self, token):
        with closing(self.connect()) as db, db:
            db.execute('DELETE FROM sessions WHERE digest=?', (sha256(token.encode()).digest(),))

    def user_ids(self):
        with closing(self.connect()) as db:
            return [row[0] for row in db.execute('SELECT id FROM users')]

    def record_open(self, user_id, event_id):
        """One authenticated foreground visit; retries reuse the same event ID."""
        if not isinstance(event_id, str):
            raise ValueError('앱 실행 기록을 확인하세요.')
        try:
            if str(UUID(event_id)) != event_id:
                raise ValueError()
        except (ValueError, AttributeError):
            raise ValueError('앱 실행 기록을 확인하세요.') from None
        with closing(self.connect()) as db, db:
            db.execute('INSERT INTO app_opens(id,user_id,created) VALUES(?,?,?) '
                       'ON CONFLICT(user_id,id) DO NOTHING', (event_id,user_id,time.time()))
        return dict(saved=True)
