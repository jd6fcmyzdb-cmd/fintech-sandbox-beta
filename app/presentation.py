"""Account-private historical presentation runs. No live rule or trade writes."""
from secrets import token_urlsafe
import time
from rule_replay import replay, preview


def choose_events(events,limit):
    if len(events)<=limit:return list(events)
    # Cover both directions and the whole year when presentation pushes are bounded.
    selected={}
    for side in ('signal_buy','signal_sell'):
        rows=[e for e in events if e['kind']==side]
        if rows:selected[rows[0]['id']]=rows[0]
    for i in range(limit):
        e=events[round(i*(len(events)-1)/max(1,limit-1))]
        if len(selected)<limit:selected[e['id']]=e
    return sorted(selected.values(),key=lambda e:(e['day'],e['id']))


def prepare(app,rule_id,symbol,limit=20,draft=None):
    if type(limit) is not int or limit not in (4,8,20):raise ValueError('시연 푸시 개수를 선택하세요.')
    result=preview(app,draft,symbol) if draft is not None else replay(app,rule_id,symbol,'history')
    if not result['points']:raise ValueError('저장된 과거 일봉이 아직 없어요. 다른 종목을 선택하세요.')
    selected=choose_events(result['events'],limit)
    now=time.time();base=time.time_ns()
    result['presentation']=dict(id=token_urlsafe(24),created=now,selected_event_ids=[e['id'] for e in selected],
        push_ids={e['id']:-base-i for i,e in enumerate(selected)},limit=limit,total=len(result['events']),
        buy=sum(e['kind']=='signal_buy' for e in result['events']),sell=sum(e['kind']=='signal_sell' for e in result['events']))
    return result


def owned(accounts,user_id,run_id):
    result=accounts.setting('presentation-'+str(user_id))
    if not result or not isinstance(run_id,str) or result['presentation']['id']!=run_id or time.time()-result['presentation']['created']>900:
        raise ValueError('이 계정의 시연이 만료됐어요. 다시 실행하세요.')
    return result


def send(accounts,push,user,run_id,event_ids):
    result=owned(accounts,user['id'],run_id);run=result['presentation']
    if not isinstance(event_ids,list) or len(event_ids)>20 or any(not isinstance(e,str) or e not in run['push_ids'] for e in event_ids):
        raise ValueError('이 시연에 포함된 신호만 전송할 수 있어요.')
    lookup={e['id']:e for e in result['events']};queued=0
    for eid in dict.fromkeys(event_ids):
        event=lookup[eid];side='매수' if event['kind']=='signal_buy' else '매도'
        body=result['rule_name']+' · 과거 기준 '+event['day']+' 장 마감\n가격 '+event['price']+' '+result['currency']+'\n'+event['summary'][:400]+'\n과거 시세로 확인한 알림 테스트입니다. 현재 매매 신호가 아닙니다.'
        queued+=push.queue(user,run['push_ids'][eid],run['created'],'[알림 테스트] '+result['name']+' · '+side+' 조건 충족',body,kind='presentation',url='/#alerts')
    return dict(queued=queued)


def report(accounts,push,user_id,run_id):
    result=owned(accounts,user_id,run_id);run=result['presentation']
    delivery=push.alert_states(user_id,list(run['push_ids'].values()),include_tests=True)
    counts={k:sum(v.get(k,0) for v in delivery.values()) for k in ('accepted','pending','sending','failed')}
    return dict(name=result['name'],rule_name=result['rule_name'],start=result['start'],end=result['end'],bars=len(result['points']),
        total=run['total'],buy=run['buy'],sell=run['sell'],selected=len(run['selected_event_ids']),delivery=counts,
        account=result['points'][-1].get('account'),comparison=result.get('comparison'),partial=result['partial'],warmup_missing=result['warmup_missing'])
