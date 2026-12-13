"""Explain cached monitoring state without claiming an unperformed evaluation."""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo


def rule_status(rule, market, workers, fulfilled=False, now=None):
    now=time.time() if now is None else now
    daily = rule['kind'] == 'indicators'
    snapshot = json.loads(market.get('indicator_snapshot') or 'null') or {}
    result = dict(state='watching', label='감시 중', reason='',
                  evaluated_as_of=rule.get('last_quote') or None,
                  received_at=snapshot.get('received_at') if daily else market.get('received_at'),
                  next_at=market.get('next_history') if daily else market.get('next_quote'),
                  cadence='장 마감 후 일봉으로 확인' if daily else '장중 약 10분 간격으로 확인')
    def status(code, label, reason):
        return dict(result, state=code, label=label, reason=reason)
    if fulfilled:
        return status('fulfilled','조건 충족','알림을 기록하고 이 규칙의 감시를 종료했어요.')
    if not rule['enabled']:
        return status('stopped','감시 종료','중지된 규칙이에요. 다시 등록하면 새 시세부터 확인해요.')
    if rule['mode'] != 'market':
        return status('test','테스트 규칙','실제 시장 시세를 감시하는 규칙이 아니에요.')
    if market.get('quote',{}).get('market',{}).get('state')=='preparing':
        return status('waiting','거래 시간 준비 중','저장된 자료를 표시하고 있어요. 거래 시간 확인이 끝나기 전에는 조건 충족으로 처리하지 않아요.')
    if any(name in workers and (not workers[name]['healthy'] or workers[name].get('retrying')) for name in ('market','reconcile')):
        return status('waiting','감시 복구 중','서버 감시 작업을 재시도하고 있어요. 확인하지 못한 조건을 충족으로 처리하지 않아요.')
    if daily:
        config=rule.get('config') or {}
        if not snapshot or any(snapshot.get(c['metric']) is None for c in config.get('conditions',[])):
            return status('waiting','데이터 대기','이 규칙에 필요한 일봉 지표가 부족해요. 자동 재조회 후 다시 확인해요.')
        session=market.get('quote',{}).get('market',{})
        close=session.get('closes_at')
        expected=close if close and now>=close+2700 else session.get('previous_close_at')
        if expected and now>=expected+2700 and snapshot.get('day','')<datetime.fromtimestamp(expected,ZoneInfo(session.get('timezone','Asia/Seoul'))).date().isoformat():
            return status('waiting','최신 일봉 대기','최근 장 마감 데이터가 아직 갱신되지 않았어요. 새 일봉을 받은 뒤 조건을 확인해요.')
        return status('scheduled','장 마감 후 확인','장중 가격으로 판단하지 않아요. 다음 장 마감 후 확정된 하루 가격으로 확인해요.')
    if market.get('error') or market.get('price') is None:
        return status('waiting','시세 대기','시세를 받지 못했어요. 서버가 재조회하며 오래된 가격으로 알리지 않아요.')
    quote=market.get('quote',{})
    if quote.get('market',{}).get('state') != 'open' and not quote.get('eligible'):
        return status('closed','장 종료·시작 전','정규장 새 시세를 기다리고 있어요. 다음 조회 예정은 거래소 일정 기준이에요.')
    if quote.get('status')=='scheduled':
        return status('scheduled','정기 갱신 대기','다음 10분 주기의 시세 조회를 기다려요. 새로 받은 시세로만 조건을 판단합니다.')
    if not quote.get('eligible'):
        return status('waiting','새 시세 대기','현재 가격은 지연되었거나 판정 가능한 시세가 아니에요. 새 시세가 오면 다시 확인해요.')
    if not rule.get('last_quote'):
        return status('waiting','첫 판정 대기','등록 후 들어오는 유효 시세로 첫 조건을 확인해요.')
    return status('watching','감시 중','조건이 맞으면 한 번 알린 뒤 이 규칙의 감시를 종료해요.')
