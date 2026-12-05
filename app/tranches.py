"""Shared fractional execution plan for replay and forward paper trading."""
from decimal import Decimal

def execute(side, price, cash, quantity, cost, params, state):
    state=dict(state);count=int(params.get(side,{}).get('parts',1));zero=Decimal(0)
    detail={};action='';filled=False
    if side=='buy' and cash>0:
        if state.get('sell_done'):
            state={}
        done=int(state.get('buy_done',0))
        if (quantity==0 or count>1) and done<count:
            base=Decimal(state.get('buy_base',str(cash)))
            spend=cash if done==count-1 else min(cash,base/count)
            units=spend/price;quantity+=units;cost+=spend;cash-=spend;filled=True
            state.update(buy_base=str(base),buy_done=done+1)
            action='가상 매수 '+str(done+1)+'/'+str(count)+'회'
            detail=dict(quantity=str(units),cash_after=str(cash),part=done+1,parts=count,allocated_cost=str(spend))
    elif side=='sell' and quantity>0:
        done=int(state.get('sell_done',0));base=Decimal(state.get('sell_base',str(quantity)))
        units=quantity if done>=count-1 else min(quantity,base/count)
        removed_cost=cost*units/quantity;proceeds=units*price
        cash+=proceeds;quantity-=units;cost-=removed_cost;filled=True
        state.update(sell_base=str(base),sell_done=done+1)
        action='가상 매도 '+str(done+1)+'/'+str(count)+'회'
        detail=dict(quantity=str(units),cash_after=str(cash),part=done+1,parts=count,realized_pnl=str(proceeds-removed_cost),trade_return_pct=str((proceeds/removed_cost-1)*100) if removed_cost else '0')
        if quantity==0:cost=zero;state={}
    if not filled:action='추가 매수 생략' if side=='buy' else '보유 주식 없음 · 매도 생략'
    return cash,quantity,cost,state,filled,action,detail
