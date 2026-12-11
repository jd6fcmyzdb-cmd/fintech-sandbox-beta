"""Conservative DART financial comparisons: same period and statement basis only."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re


def reporting_period(today):
    # Use a completed reporting period after its normal filing window.
    candidates=[]
    for year in (today.year-1,today.year):
        for month,day,code,lag,label in [(3,31,'11013',45,'1분기'),(6,30,'11012',45,'2분기'),(9,30,'11014',45,'3분기'),(12,31,'11011',90,'연간')]:
            end=date(year,month,day)
            if end+timedelta(days=lag)<=today:candidates.append((end,year,code,label))
    end,year,code,label=max(candidates)
    return dict(year=str(year),code=code,end=end.isoformat(),label=f'{year}년 {label}')


def amount(value):
    text=str(value or '').strip().replace(',','')
    if text.startswith('(') and text.endswith(')'):text='-'+text[1:-1]
    try:result=Decimal(text)
    except InvalidOperation:return None
    return result if result.is_finite() else None


def parse_financials(rows,period,basis,now):
    result={}
    accounts={'revenue':({'ifrs-full_Revenue'},{'매출액','수익(매출액)','영업수익'}),
              'operating_profit':({'dart_OperatingIncomeLoss'},{'영업이익','영업이익(손실)'})}
    for metric,(ids,names) in accounts.items():
        matches=[r for r in rows if r.get('sj_div') in ('IS','CIS') and r.get('bsns_year')==period['year'] and r.get('reprt_code')==period['code'] and (r.get('account_id') in ids or r.get('account_nm','').replace(' ','') in names)]
        # Multiple different matches are ambiguous: do not guess an account.
        pairs=[]
        for row in matches:
            prior='frmtrm_amount' if period['code']=='11011' else 'frmtrm_q_amount'
            current,previous=amount(row.get('thstrm_amount')),amount(row.get(prior))
            receipt=row.get('rcept_no','');currency=row.get('currency','')
            if current is None or previous is None or currency!='KRW' or not re.fullmatch(r'\d{14}',receipt):continue
            if receipt[:8]>datetime_day(now):continue
            pairs.append(dict(current=str(current),previous=str(previous),currency=currency,receipt=receipt,
                              account=row.get('account_nm',''),prior_field=prior))
        unique={(p['current'],p['previous'],p['receipt']) for p in pairs}
        if len(unique)==1:result[metric]=pairs[0]
    if not result:return None
    return dict(period=period,basis=basis,source='OpenDART',collected_at=now,metrics=result)


def datetime_day(now):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(now,ZoneInfo('Asia/Seoul')).strftime('%Y%m%d')
