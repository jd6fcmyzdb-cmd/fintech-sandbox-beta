"""Free SEC XBRL: same concept, currency, duration and filing comparisons."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
import re

# Public identifiers from SEC company_tickers.json, matched to the supported catalog.
CIKS = {'AAPL': '0000320193',
 'ABBV': '0001551152',
 'ADBE': '0000796343',
 'AMAT': '0000006951',
 'AMD': '0000002488',
 'AMZN': '0001018724',
 'ASML': '0000937966',
 'AVGO': '0001730168',
 'AXP': '0000004962',
 'BAC': '0000070858',
 'BRK.B': '0001067983',
 'CAT': '0000018230',
 'COST': '0000909832',
 'CRM': '0001108524',
 'CSCO': '0000858877',
 'CVX': '0000093410',
 'DIS': '0001744489',
 'GOOGL': '0001652044',
 'GS': '0000886982',
 'IBM': '0000051143',
 'INTC': '0000050863',
 'JNJ': '0000200406',
 'JPM': '0000019617',
 'KLAC': '0000319201',
 'KO': '0000021344',
 'LLY': '0000059478',
 'LRCX': '0000707549',
 'MA': '0001141391',
 'MCD': '0000063908',
 'META': '0001326801',
 'MS': '0000895421',
 'MSFT': '0000789019',
 'MU': '0000723125',
 'NFLX': '0001065280',
 'NKE': '0000320187',
 'NVDA': '0001045810',
 'ORCL': '0001341439',
 'PEP': '0000077476',
 'PFE': '0000078003',
 'PG': '0000080424',
 'PLTR': '0001321655',
 'QCOM': '0000804328',
 'TSLA': '0001318605',
 'TSM': '0001046179',
 'TXN': '0000097476',
 'UNH': '0000731766',
 'V': '0001403161',
 'WFC': '0000072971',
 'WMT': '0000104169',
 'XOM': '0002115436'}

FORMS=frozenset(('10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','40-F/A','6-K','6-K/A'))
CURRENCIES=frozenset(('USD','EUR','TWD','JPY','CNY','KRW','GBP','CHF','CAD','HKD'))
CONCEPTS={
 'revenue': [('us-gaap',t) for t in ('RevenueFromContractWithCustomerExcludingAssessedTax','RevenueFromContractWithCustomerIncludingAssessedTax','Revenues','SalesRevenueNet','RevenuesNetOfInterestExpense')]+[('ifrs-full','Revenue'),('ifrs-full','RevenueFromContractsWithCustomers')],
 'operating_profit':[('us-gaap','OperatingIncomeLoss'),('ifrs-full','ProfitLossFromOperatingActivities')]
}


def filing_url(cik,accession):
    if not re.fullmatch(r'\d{10}',str(cik)) or not re.fullmatch(r'\d{10}-\d{2}-\d{6}',str(accession)):return ''
    return 'https://www.sec.gov/Archives/edgar/data/'+str(int(cik))+'/'+accession.replace('-','')+'/'+accession+'-index.html'


def fact_row(row,today):
    try:
        start=date.fromisoformat(row['start']);end=date.fromisoformat(row['end']);filed=date.fromisoformat(row['filed'])
        value=Decimal(str(row['val']))
    except (KeyError,ValueError,TypeError,InvalidOperation):return None
    if isinstance(row.get('val'),bool) or not value.is_finite() or not start<=end<=filed<=today:return None
    if row.get('form') not in FORMS or not re.fullmatch(r'\d{10}-\d{2}-\d{6}',str(row.get('accn',''))):return None
    days=(end-start).days+1
    kind='quarter' if 70<=days<=110 else 'annual' if 330<=days<=380 else None
    if not kind:return None  # In particular, never compare a nine-month YTD with a quarter.
    return dict(start=start,end=end,filed=filed,value=str(value),days=days,kind=kind,accn=row['accn'],form=row['form'])


def parse_sec_financials(data,cik,now):
    if not re.fullmatch(r'\d{10}',str(cik)) or str(data.get('cik','')).zfill(10)!=cik:return None
    today=datetime.fromtimestamp(now,ZoneInfo('America/New_York')).date()
    groups={}
    for metric,concepts in CONCEPTS.items():
        for priority,(taxonomy,tag) in enumerate(concepts):
            concept=data.get('facts',{}).get(taxonomy,{}).get(tag,{})
            for currency,raw in concept.get('units',{}).items():
                if currency not in CURRENCIES:continue
                rows=[clean for r in raw if (clean:=fact_row(r,today)) is not None]
                by_filing={}
                for r in rows:by_filing.setdefault(r['accn'],[]).append(r)
                for current in rows:
                    age=(today-current['end']).days
                    if age>(210 if current['kind']=='quarter' else 450):continue
                    pairs=[]
                    for prior in by_filing[current['accn']]:
                        if prior['kind']!=current['kind'] or prior['filed']!=current['filed']:continue
                        if not 345<=(current['end']-prior['end']).days<=385 or not 345<=(current['start']-prior['start']).days<=385 or abs(current['days']-prior['days'])>10:continue
                        pairs.append(prior)
                    periods={(p['start'],p['end'],p['value']) for p in pairs}
                    if len(periods)!=1:continue
                    prior=pairs[0]
                    # Conflicting values for one fact/context are not resolved by guessing.
                    values={r['value'] for r in by_filing[current['accn']] if r['start']==current['start'] and r['end']==current['end']}
                    if len(values)!=1:continue
                    key=(current['end'],current['kind'],current['filed'],current['start'],prior['start'],prior['end'],currency,current['accn'],current['form'])
                    group=groups.setdefault(key,{})
                    if metric in group and group[metric]['priority']<=priority:continue
                    group[metric]=dict(current=current['value'],previous=prior['value'],currency=currency,
                                      receipt=current['accn'],account=concept.get('label',tag),taxonomy=taxonomy,concept=tag,
                                      current_start=current['start'].isoformat(),current_end=current['end'].isoformat(),
                                      previous_start=prior['start'].isoformat(),previous_end=prior['end'].isoformat(),
                                      filed=current['filed'].isoformat(),form=current['form'],priority=priority,
                                      url=filing_url(cik,current['accn']))
    if not groups:return None
    # Latest period; prefer a direct three-month fact when both periods end together.
    key=max(groups,key=lambda k:(k[0],k[1]=='quarter',k[2],len(groups[k]),k[6]=='USD',k[7]))
    end,kind,filed,start,prior_start,prior_end,currency,accession,form=key
    metrics=groups[key]
    for row in metrics.values():row.pop('priority',None)
    return dict(source='SEC EDGAR',basis='entity-wide',cik=cik,entity_name=str(data.get('entityName',''))[:200],
                collected_at=now,currency=currency,filed=filed.isoformat(),form=form,url=filing_url(cik,accession),
                period=dict(kind=kind,start=start.isoformat(),end=end.isoformat(),previous_start=prior_start.isoformat(),previous_end=prior_end.isoformat(),
                            label=start.isoformat()+' ~ '+end.isoformat()+(' · 3개월' if kind=='quarter' else ' · 연간')),
                metrics=metrics)
