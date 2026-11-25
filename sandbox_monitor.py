"""Persistent, read-only price monitoring for sandbox rules."""

import asyncio
from bisect import bisect_right
import json
import os
import re
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])
DB_PATH = Path(os.getenv("SANDBOX_DB_PATH", str(Path(__file__).with_name("sandbox_monitor.db"))))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
POLL_SECONDS = max(60, int(os.getenv("SANDBOX_POLL_SECONDS", "3600")))
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
YAHOO_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; fintech-sandbox/1.0)"}
monitor_task: Optional[asyncio.Task] = None
monitor_wakeup: Optional[asyncio.Event] = None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def db_connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_db() -> None:
    with db_connect() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, data TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS sandbox_rules (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        connection.execute("""CREATE TABLE IF NOT EXISTS sandbox_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id TEXT NOT NULL, ticker TEXT NOT NULL,
            event_type TEXT NOT NULL, message TEXT NOT NULL, price REAL NOT NULL, created_at TEXT NOT NULL
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS sandbox_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id TEXT NOT NULL, rule_name TEXT NOT NULL,
            ticker TEXT NOT NULL, ticker_name TEXT NOT NULL, signal_type TEXT NOT NULL,
            decision TEXT NOT NULL, message TEXT NOT NULL, price REAL, details TEXT NOT NULL,
            event_id INTEGER UNIQUE,
            created_at TEXT NOT NULL
        )""")
        audit_columns = {row["name"] for row in connection.execute("PRAGMA table_info(sandbox_audit_logs)")}
        if "event_id" not in audit_columns:
            connection.execute("ALTER TABLE sandbox_audit_logs ADD COLUMN event_id INTEGER")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sandbox_audit_event_id ON sandbox_audit_logs(event_id)")
        known_rules = {
            row["id"]: json.loads(row["data"])
            for row in connection.execute("SELECT id, data FROM sandbox_rules").fetchall()
        }
        legacy_events = connection.execute(
            """SELECT e.* FROM sandbox_events e LEFT JOIN sandbox_audit_logs a ON a.event_id=e.id
            WHERE a.id IS NULL ORDER BY e.id"""
        ).fetchall()
        for event in legacy_events:
            existing_audit = connection.execute(
                """SELECT id FROM sandbox_audit_logs WHERE event_id IS NULL AND rule_id=? AND ticker=?
                AND signal_type=? AND message=? ORDER BY id LIMIT 1""",
                (event["rule_id"], event["ticker"], event["event_type"], event["message"]),
            ).fetchone()
            if existing_audit:
                connection.execute("UPDATE sandbox_audit_logs SET event_id=? WHERE id=?", (event["id"], existing_audit["id"]))
                continue
            rule = known_rules.get(event["rule_id"], {})
            target = next((item for item in rule.get("targets", []) if item.get("ticker") == event["ticker"]), {})
            connection.execute(
                """INSERT INTO sandbox_audit_logs
                (rule_id, rule_name, ticker, ticker_name, signal_type, decision, message, price, details, event_id, created_at)
                VALUES(?, ?, ?, ?, ?, 'notification_queued', ?, ?, ?, ?, ?)""",
                (event["rule_id"], rule.get("name", "삭제된 룰"), event["ticker"],
                 target.get("name", event["ticker"]), event["event_type"], event["message"], event["price"],
                 json.dumps({"migratedFromEvent": True}), event["id"], event["created_at"]),
            )


initialize_db()


class SandboxParameters(BaseModel):
    timing: int = Field(ge=0, le=100)
    splitCount: int = Field(ge=1, le=5)
    takeProfit: float = Field(ge=5, le=30)
    stopLoss: float = Field(ge=3, le=15)
    safetyMode: int = Field(ge=0, le=100)


class SandboxTarget(BaseModel):
    ticker: str
    name: str
    referencePrice: float = Field(default=0, ge=0)

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized or not re.fullmatch(r"[A-Z0-9.^=_-]{1,24}", normalized):
            raise ValueError("Invalid ticker")
        return normalized


class SandboxRuleCreate(BaseModel):
    id: str
    name: str
    targets: List[SandboxTarget] = Field(min_length=1, max_length=30)
    parameters: SandboxParameters
    forwardReturn: float = 0
    mdd: float = 0
    winRate: float = 0


class BacktestTarget(BaseModel):
    ticker: str
    name: str

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, value: str) -> str:
        return SandboxTarget.valid_ticker(value)


class BacktestRequest(BaseModel):
    targets: List[BacktestTarget] = Field(min_length=1, max_length=20)
    parameters: SandboxParameters
    startDate: date
    endDate: date

    @field_validator("endDate")
    @classmethod
    def valid_date_range(cls, end_date: date, info):
        start_date = info.data.get("startDate")
        if start_date and end_date <= start_date:
            raise ValueError("endDate must be later than startDate")
        return end_date


class SandboxRestoreRequest(BaseModel):
    rules: List[dict] = Field(default_factory=list, max_length=1000)
    events: List[dict] = Field(default_factory=list, max_length=100000)
    auditLogs: List[dict] = Field(default_factory=list, max_length=100000)


def read_rules() -> List[dict]:
    with db_connect() as connection:
        rows = connection.execute("SELECT data FROM sandbox_rules ORDER BY rowid DESC").fetchall()
    return [json.loads(row["data"]) for row in rows]


def write_rule(rule: dict) -> None:
    with db_connect() as connection:
        connection.execute(
            "INSERT INTO sandbox_rules(id, data) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (rule["id"], json.dumps(rule, ensure_ascii=False)),
        )


def fetch_chart(symbol: str, period: str, interval: str) -> dict:
    url = f"{YAHOO_CHART_URL.format(quote(symbol, safe='^=.-'))}?range={period}&interval={interval}"
    request = Request(url, headers=YAHOO_HEADERS)
    try:
        with urlopen(request, timeout=12) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError) as error:
        raise RuntimeError(f"Quote provider request failed for {symbol}: {error}") from error
    chart = payload.get("chart", {})
    if chart.get("error"):
        raise RuntimeError(f"Quote provider rejected {symbol}: {chart['error'].get('description', 'unknown error')}")
    results = chart.get("result") or []
    if not results:
        raise RuntimeError(f"Quote provider returned no data for {symbol}")
    return results[0]


def fetch_historical_bars(symbol: str, start_date: date, end_date: date) -> List[dict]:
    warmup_start = start_date - timedelta(days=370)
    period1 = int(datetime.combine(warmup_start, time.min, timezone.utc).timestamp())
    period2 = int(datetime.combine(end_date + timedelta(days=1), time.min, timezone.utc).timestamp())
    params = urlencode({"period1": period1, "period2": period2, "interval": "1d", "events": "history", "includeAdjustedClose": "true"})
    url = f"{YAHOO_CHART_URL.format(quote(symbol, safe='^=.-'))}?{params}"
    request = Request(url, headers=YAHOO_HEADERS)
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError) as error:
        raise RuntimeError(f"과거 시세 조회 실패 ({symbol}): {error}") from error
    chart = payload.get("chart", {})
    if chart.get("error"):
        raise RuntimeError(f"과거 시세 제공자가 {symbol} 요청을 거부했습니다: {chart['error'].get('description', 'unknown error')}")
    results = chart.get("result") or []
    if not results:
        return []
    result = results[0]
    indicators = result.get("indicators", {})
    quote_data = (indicators.get("quote") or [{}])[0]
    adjusted_values = ((indicators.get("adjclose") or [{}])[0]).get("adjclose") or []
    timezone_name = result.get("meta", {}).get("exchangeTimezoneName", "UTC")
    try:
        exchange_zone = ZoneInfo(timezone_name)
    except Exception:
        exchange_zone = timezone.utc
    bars = []
    for index, timestamp in enumerate(result.get("timestamp") or []):
        raw_close = (quote_data.get("close") or [None] * (index + 1))[index]
        if raw_close is None:
            continue
        adjusted_close = adjusted_values[index] if index < len(adjusted_values) else None
        factor = float(adjusted_close) / float(raw_close) if adjusted_close else 1.0
        candle_date = datetime.fromtimestamp(timestamp, exchange_zone).date()
        bars.append({
            "date": candle_date.isoformat(),
            "open": float(quote_data["open"][index]) * factor if quote_data.get("open") and quote_data["open"][index] is not None else float(raw_close) * factor,
            "high": float(quote_data["high"][index]) * factor if quote_data.get("high") and quote_data["high"][index] is not None else float(raw_close) * factor,
            "low": float(quote_data["low"][index]) * factor if quote_data.get("low") and quote_data["low"][index] is not None else float(raw_close) * factor,
            "close": float(adjusted_close or raw_close),
        })
    return bars


def clean_series(values: Optional[list]) -> List[float]:
    return [float(value) for value in (values or []) if value is not None]


def sma(values: List[float], length: int) -> Optional[float]:
    if len(values) < length:
        return None
    return sum(values[-length:]) / length


def ema(values: List[float], length: int) -> Optional[float]:
    if len(values) < length:
        return None
    multiplier = 2 / (length + 1)
    result = sum(values[:length]) / length
    for value in values[length:]:
        result = (value - result) * multiplier + result
    return result


def rsi(values: List[float], length: int = 14) -> Optional[float]:
    if len(values) <= length:
        return None
    changes = [values[index] - values[index - 1] for index in range(1, len(values))][-length:]
    average_gain = sum(max(change, 0) for change in changes) / length
    average_loss = sum(max(-change, 0) for change in changes) / length
    if average_loss == 0:
        return 100.0 if average_gain else 50.0
    return 100 - (100 / (1 + average_gain / average_loss))


def simulate_backtest_target(target: dict, bars: List[dict], benchmark_bars: List[dict], request: BacktestRequest, allocation: float) -> dict:
    parameters = request.parameters.model_dump()
    bars_by_date = {bar["date"]: bar for bar in bars}
    benchmark_dates = [bar["date"] for bar in benchmark_bars]
    benchmark_closes = [bar["close"] for bar in benchmark_bars]
    all_dates = sorted(bars_by_date)
    in_range_dates = [day for day in all_dates if request.startDate.isoformat() <= day <= request.endDate.isoformat()]
    if not in_range_dates:
        raise HTTPException(status_code=422, detail=f"{target['ticker']}의 선택 기간 과거 시세가 없습니다.")

    cash = allocation
    shares = 0.0
    entry_fill: Optional[float] = None
    entry_date: Optional[str] = None
    entry_signal_date: Optional[str] = None
    pending_entry: Optional[str] = None
    has_entered = False
    trade: Optional[dict] = None
    blocked_entries = 0
    values: Dict[str, float] = {}
    benchmark_values: Dict[str, float] = {}
    benchmark_start: Optional[float] = None
    warmup_dates = [day for day in all_dates if day < in_range_dates[0]]
    closes = [bars_by_date[day]["close"] for day in warmup_dates]
    highs = [bars_by_date[day]["high"] for day in warmup_dates]
    previous_target_close: Optional[float] = closes[-1] if closes else None
    commission = 0.001
    slippage = 0.0005

    for day in in_range_dates:
        bar = bars_by_date[day]
        if pending_entry:
            entry_fill = bar["open"] * (1 + slippage)
            shares = cash / (entry_fill * (1 + commission))
            cash = 0.0
            entry_date = day
            entry_signal_date = pending_entry
            pending_entry = None
            has_entered = True
            trade = {
                "ticker": target["ticker"], "name": target["name"], "signalDate": entry_signal_date,
                "entryDate": entry_date, "entryPrice": entry_fill, "exitDate": None, "exitPrice": None,
                "exitReason": "기간 내 미청산", "status": "open", "returnPct": 0.0,
            }

        if shares and entry_fill is not None:
            stop_price = entry_fill * (1 - parameters["stopLoss"] / 100)
            take_profit_price = entry_fill * (1 + parameters["takeProfit"] / 100)
            exit_reason, raw_exit_price = None, None
            if bar["open"] <= stop_price:
                exit_reason, raw_exit_price = "stop_loss", bar["open"]
            elif bar["open"] >= take_profit_price:
                exit_reason, raw_exit_price = "take_profit", bar["open"]
            elif bar["low"] <= stop_price:
                exit_reason, raw_exit_price = "stop_loss", stop_price
            elif bar["high"] >= take_profit_price:
                exit_reason, raw_exit_price = "take_profit", take_profit_price
            if exit_reason and raw_exit_price is not None:
                exit_fill = raw_exit_price * (1 - slippage)
                cash += shares * exit_fill * (1 - commission)
                shares = 0.0
                trade.update({"exitDate": day, "exitPrice": exit_fill, "exitReason": exit_reason, "status": "closed"})
                trade["returnPct"] = (cash / allocation - 1) * 100

        current_price = bar["close"]
        closes.append(current_price)
        highs.append(bar["high"])
        threshold = timing_threshold(parameters["timing"])
        if threshold is None:
            ema20, ema60 = ema(closes, 20), ema(closes, 60)
            high52w = max(highs[-252:]) if highs else None
            entry_met = bool(high52w and ema20 and ema60 and current_price >= high52w * 0.97 and ema20 > ema60)
        else:
            current_rsi, sma20 = rsi(closes), sma(closes, 20)
            entry_met = bool(current_rsi is not None and sma20 and previous_target_close and
                             current_rsi <= threshold and current_price <= sma20 * 0.95 and current_price > previous_target_close)

        if entry_met and not has_entered and not pending_entry:
            safe_to_enter = True
            if parameters["safetyMode"] < 60:
                benchmark_index = bisect_right(benchmark_dates, day) - 1
                benchmark_history = benchmark_closes[max(0, benchmark_index - 199):benchmark_index + 1]
                benchmark_average = sma(benchmark_history, 200) if benchmark_index >= 0 else None
                safe_to_enter = bool(benchmark_index >= 0 and benchmark_average and
                                     benchmark_closes[benchmark_index] >= benchmark_average)
            if safe_to_enter:
                pending_entry = day
            else:
                blocked_entries += 1

        current_equity = cash + shares * current_price
        values[day] = current_equity
        benchmark_index = bisect_right(benchmark_dates, day) - 1
        if benchmark_index >= 0:
            benchmark_price = benchmark_closes[benchmark_index]
            if benchmark_start is None:
                benchmark_start = benchmark_price
            benchmark_values[day] = allocation * benchmark_price / benchmark_start
        previous_target_close = current_price

    last_day = in_range_dates[-1]
    if trade and trade["status"] == "open" and entry_fill is not None:
        trade["returnPct"] = (values[last_day] / allocation - 1) * 100
    return {"values": values, "benchmarkValues": benchmark_values, "trade": trade,
            "blockedEntries": blocked_entries, "tradingDays": len(in_range_dates), "actualStartDate": in_range_dates[0],
            "actualEndDate": last_day}


async def run_backtest(payload: BacktestRequest) -> dict:
    if (payload.endDate - payload.startDate).days > 3660:
        raise HTTPException(status_code=422, detail="백테스트 기간은 최대 10년까지 선택할 수 있습니다.")
    if len({target.ticker for target in payload.targets}) != len(payload.targets):
        raise HTTPException(status_code=422, detail="대상 종목이 중복되었습니다.")
    targets = [target.model_dump() for target in payload.targets]
    symbols = {target["ticker"] for target in targets}
    symbols.update(benchmark_for(target["ticker"]) for target in targets)
    try:
        fetched = await asyncio.gather(*(
            asyncio.to_thread(fetch_historical_bars, symbol, payload.startDate, payload.endDate)
            for symbol in symbols
        ))
        historical = dict(zip(symbols, fetched))
    except RuntimeError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    simulations = []
    allocation = 100.0 / len(targets)
    for target in targets:
        benchmark_symbol = benchmark_for(target["ticker"])
        benchmark_bars = historical.get(benchmark_symbol)
        if not benchmark_bars:
            raise HTTPException(status_code=502, detail=f"벤치마크 시세({benchmark_symbol})를 가져오지 못했습니다.")
        simulations.append(simulate_backtest_target(
            target, historical[target["ticker"]], benchmark_bars, payload, allocation,
        ))

    dates = sorted({day for simulation in simulations for day in simulation["values"]})
    if not dates:
        raise HTTPException(status_code=422, detail="선택 기간에 거래일 데이터가 없습니다.")
    equity_curve, benchmark_curve = [], []
    previous_values = [allocation] * len(simulations)
    previous_benchmarks = [allocation] * len(simulations)
    for day in dates:
        daily_values, daily_benchmarks = [], []
        for index, simulation in enumerate(simulations):
            if day in simulation["values"]:
                previous_values[index] = simulation["values"][day]
            if day in simulation["benchmarkValues"]:
                previous_benchmarks[index] = simulation["benchmarkValues"][day]
            daily_values.append(previous_values[index])
            daily_benchmarks.append(previous_benchmarks[index])
        equity_curve.append({"date": day, "value": sum(daily_values)})
        benchmark_curve.append({"date": day, "value": sum(daily_benchmarks)})

    peak, max_drawdown = 100.0, 0.0
    for point in equity_curve:
        peak = max(peak, point["value"])
        max_drawdown = max(max_drawdown, (peak - point["value"]) / peak * 100)
    final_value = equity_curve[-1]["value"]
    benchmark_final = benchmark_curve[-1]["value"]
    trades = [simulation["trade"] for simulation in simulations if simulation["trade"]]
    closed_trades = [trade for trade in trades if trade["status"] == "closed"]
    win_rate = (sum(trade["returnPct"] > 0 for trade in closed_trades) / len(closed_trades) * 100) if closed_trades else None
    start_actual = min(simulation["actualStartDate"] for simulation in simulations)
    end_actual = max(simulation["actualEndDate"] for simulation in simulations)
    return {
        "startDate": payload.startDate.isoformat(), "endDate": payload.endDate.isoformat(),
        "actualStartDate": start_actual, "actualEndDate": end_actual,
        "tradingDays": len(dates), "initialValue": 100.0, "finalValue": round(final_value, 4),
        "totalReturn": round(final_value - 100, 4), "mdd": round(max_drawdown, 4),
        "benchmarkReturn": round(benchmark_final - 100, 4), "winRate": round(win_rate, 2) if win_rate is not None else None,
        "tradeCount": len(trades), "closedTradeCount": len(closed_trades),
        "blockedEntryCount": sum(simulation["blockedEntries"] for simulation in simulations),
        "equityCurve": [{"date": point["date"], "returnPct": round(point["value"] - 100, 4)} for point in equity_curve],
        "benchmarkCurve": [{"date": point["date"], "returnPct": round(point["value"] - 100, 4)} for point in benchmark_curve],
        "trades": trades,
        "assumptions": [
            "Yahoo Finance 일봉의 배당·분할 조정 가격을 사용합니다.",
            "종가 기준으로 신호를 판정하고 다음 거래일 시가에 진입합니다.",
            "목표가와 손절가가 같은 날 모두 닿으면 보수적으로 손절을 우선하며, 시가 갭은 시가 체결로 계산합니다.",
            "매수·매도에 각각 수수료 0.10%와 슬리피지 0.05%를 반영합니다.",
            "분할 횟수별 추가 진입 조건이 아직 룰에 없어 분할 횟수는 체결 가격과 수익률에 반영되지 않으며, 종목별 최초 진입만 시뮬레이션합니다.",
            "선택 종목에 초기 자산을 동일 비중으로 배분하고 현금 보유 기간도 성과에 포함합니다.",
        ],
    }


def benchmark_for(ticker: str) -> str:
    return "^KS11" if ticker.endswith((".KS", ".KQ")) else "SPY"


async def get_market_snapshot(ticker: str) -> dict:
    def load() -> dict:
        daily = fetch_chart(ticker, "1y", "1d")
        intraday = fetch_chart(ticker, "1d", "1m")
        daily_quote = daily.get("indicators", {}).get("quote", [{}])[0]
        closes = clean_series(daily_quote.get("close"))
        highs = clean_series(daily_quote.get("high"))
        current = intraday.get("meta", {}).get("regularMarketPrice")
        if current is None:
            current = daily.get("meta", {}).get("regularMarketPrice")
        if current is None and closes:
            current = closes[-1]
        if current is None:
            raise RuntimeError(f"No current price available for {ticker}")
        timestamps = intraday.get("timestamp") or daily.get("timestamp") or []
        price_time = datetime.fromtimestamp(timestamps[-1], timezone.utc).isoformat() if timestamps else utc_now()
        return {
            "ticker": ticker, "price": float(current),
            "currency": intraday.get("meta", {}).get("currency") or daily.get("meta", {}).get("currency"),
            "priceTime": price_time, "rsi14": rsi(closes), "sma20": sma(closes, 20),
            "sma200": sma(closes, 200), "ema20": ema(closes, 20), "ema60": ema(closes, 60),
            "high52w": max(highs[-252:]) if highs else None, "previousClose": closes[-1] if closes else None,
        }
    return await asyncio.to_thread(load)


async def cached_market_snapshot(ticker: str, cache: Dict[str, asyncio.Task]) -> dict:
    if ticker not in cache:
        cache[ticker] = asyncio.create_task(get_market_snapshot(ticker))
    return await cache[ticker]


async def get_portfolio_market_snapshot(ticker: str, cache: Dict[str, asyncio.Task]) -> dict:
    snapshot = await cached_market_snapshot(ticker, cache)
    source_currency = snapshot.get("currency") or "KRW"
    if source_currency == "KRW":
        return {**snapshot, "sourceCurrency": "KRW", "fxRate": 1.0, "currency": "KRW"}
    if source_currency != "USD":
        raise RuntimeError(f"Unsupported portfolio quote currency: {source_currency}")

    fx_snapshot = await cached_market_snapshot("KRW=X", cache)
    fx_rate = float(fx_snapshot["price"])
    return {
        **snapshot,
        "price": round(float(snapshot["price"]) * fx_rate, 2),
        "currency": "KRW",
        "sourceCurrency": source_currency,
        "fxRate": fx_rate,
    }


async def refresh_portfolio_quotes(cache: Dict[str, asyncio.Task]) -> None:
    with db_connect() as connection:
        row = connection.execute("SELECT data FROM app_state WHERE key='portfolio'").fetchone()
    if row is None:
        return

    state = json.loads(row["data"])
    stocks = [
        stock
        for portfolio in state.get("portfolios", [])
        for stock in portfolio.get("stocks", [])
        if stock.get("ticker", "").upper() != "CASH"
    ]
    results = await asyncio.gather(
        *(get_portfolio_market_snapshot(stock["ticker"].upper(), cache) for stock in stocks),
        return_exceptions=True,
    )
    changed = False
    for stock, snapshot in zip(stocks, results):
        if isinstance(snapshot, Exception):
            message = f"시세 갱신 실패: {type(snapshot).__name__}"
            if stock.get("quoteError") != message:
                stock["quoteError"] = message
                changed = True
            continue
        if (
            stock.get("currentPrice") != snapshot["price"]
            or stock.get("priceTime") != snapshot["priceTime"]
            or stock.get("currency") != snapshot["currency"]
            or stock.get("sourceCurrency") != snapshot["sourceCurrency"]
            or stock.get("fxRate") != snapshot["fxRate"]
            or stock.get("quoteError") is not None
        ):
            stock["currentPrice"] = snapshot["price"]
            stock["priceTime"] = snapshot["priceTime"]
            stock["currency"] = "KRW"
            stock["sourceCurrency"] = snapshot["sourceCurrency"]
            stock["fxRate"] = snapshot["fxRate"]
            stock["quoteError"] = None
            changed = True

    for portfolio in state.get("portfolios", []):
        portfolio_stocks = [
            stock for stock in portfolio.get("stocks", [])
            if stock.get("ticker", "").upper() != "CASH"
        ]
        if portfolio_stocks and all(
            float(stock.get("quantity") or 0) > 0 and float(stock.get("currentPrice") or 0) > 0
            for stock in portfolio_stocks
        ):
            values = [float(stock["currentPrice"]) * float(stock["quantity"]) for stock in portfolio_stocks]
            total_value = sum(values)
            if total_value > 0:
                for stock, value in zip(portfolio_stocks, values):
                    updated_weight = round(value / total_value * 100, 4)
                    if stock.get("weight") != updated_weight:
                        stock["weight"] = updated_weight
                        changed = True

    if changed:
        with db_connect() as connection:
            connection.execute(
                "UPDATE app_state SET data=? WHERE key='portfolio'",
                (json.dumps(state, ensure_ascii=False),),
            )


def timing_threshold(timing: int) -> Optional[float]:
    if timing >= 75:
        return None
    if timing <= 45:
        return 25 + (timing / 45) * 10
    return 35 + ((timing - 45) / 30) * 10


def record_audit_log(
    rule: dict, target: dict, signal_type: str, decision: str, message: str,
    price: Optional[float], details: Optional[dict] = None, event_id: Optional[int] = None,
) -> None:
    with db_connect() as connection:
        connection.execute(
            """INSERT INTO sandbox_audit_logs
            (rule_id, rule_name, ticker, ticker_name, signal_type, decision, message, price, details, event_id, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (rule.get("id", "__system__"), rule.get("name", "시스템 알림"), target["ticker"],
             target.get("name", target["ticker"]), signal_type, decision, message, price,
             json.dumps(details or {}, ensure_ascii=False), event_id, utc_now()),
        )


def send_telegram_notification(message: str) -> dict:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        return {"status": "in_app_only", "channel": "app"}

    payload = urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        if not result.get("ok"):
            return {"status": "notification_failed", "channel": "telegram", "error": "Telegram rejected the message"}
        return {"status": "notification_sent", "channel": "telegram"}
    except Exception as error:
        return {"status": "notification_failed", "channel": "telegram", "error": type(error).__name__}


def update_event_delivery(event_id: int, delivery: dict) -> None:
    with db_connect() as connection:
        row = connection.execute("SELECT details FROM sandbox_audit_logs WHERE event_id=?", (event_id,)).fetchone()
        if row is None:
            return
        details = json.loads(row["details"] or "{}")
        details["delivery"] = delivery
        connection.execute(
            "UPDATE sandbox_audit_logs SET decision=?, details=? WHERE event_id=?",
            (delivery["status"], json.dumps(details, ensure_ascii=False), event_id),
        )


async def add_event(rule: dict, target: dict, event_type: str, message: str, price: float) -> bool:
    fired = target.setdefault("firedSignals", [])
    if event_type in fired:
        return False
    fired.append(event_type)
    created_at = utc_now()
    with db_connect() as connection:
        cursor = connection.execute(
            "INSERT INTO sandbox_events(rule_id, ticker, event_type, message, price, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (rule["id"], target["ticker"], event_type, message, price, created_at),
        )
    event_id = int(cursor.lastrowid)
    record_audit_log(
        rule, target, event_type, "notification_queued", message, price,
        {"referencePrice": target.get("referencePrice"), "parameters": rule.get("parameters", {})}, event_id,
    )
    delivery = await asyncio.to_thread(send_telegram_notification, message)
    await asyncio.to_thread(update_event_delivery, event_id, delivery)
    rule["lastSignal"] = message
    rule["lastEventAt"] = created_at
    return True


async def check_rule(rule: dict, benchmarks: Dict[str, dict], snapshot_cache: Dict[str, asyncio.Task]) -> None:
    parameters = rule["parameters"]
    snapshots = await asyncio.gather(
        *(cached_market_snapshot(target["ticker"], snapshot_cache) for target in rule["targets"]), return_exceptions=True
    )
    for target, snapshot in zip(rule["targets"], snapshots):
        if isinstance(snapshot, Exception):
            target["quoteError"] = str(snapshot)
            continue
        target.pop("quoteError", None)
        target.update({
            "currentPrice": snapshot["price"], "currency": snapshot["currency"],
            "priceTime": snapshot["priceTime"], "checkedAt": utc_now(),
            "rsi14": snapshot["rsi14"],
        })
        reference_price = target.get("referencePrice") or snapshot["price"]
        target["referencePrice"] = reference_price
        price = snapshot["price"]
        take_profit_price = reference_price * (1 + parameters["takeProfit"] / 100)
        stop_loss_price = reference_price * (1 - parameters["stopLoss"] / 100)
        if price >= take_profit_price:
            await add_event(rule, target, "take_profit",
                      f"{target['name']} ({target['ticker']}) 목표 익절가 도달: {price:,.2f} "
                      f"(평단 기준 {reference_price:,.2f}, +{parameters['takeProfit']}%)", price)
        elif price <= stop_loss_price:
            await add_event(rule, target, "stop_loss",
                      f"{target['name']} ({target['ticker']}) 손절 기준가 도달: {price:,.2f} "
                      f"(평단 기준 {reference_price:,.2f}, -{parameters['stopLoss']}%)", price)

        threshold = timing_threshold(parameters["timing"])
        entry_met, entry_reason = False, ""
        if threshold is None:
            high52w = snapshot.get("high52w")
            if high52w and snapshot.get("ema20") and snapshot.get("ema60"):
                entry_met = price >= high52w * 0.97 and snapshot["ema20"] > snapshot["ema60"]
                entry_reason = "52주 신고가 3% 이내 및 EMA20 > EMA60 돌파 조건"
        else:
            current_rsi, sma20, previous_close = snapshot.get("rsi14"), snapshot.get("sma20"), snapshot.get("previousClose")
            if current_rsi is not None and sma20 and previous_close:
                entry_met = current_rsi <= threshold and price <= sma20 * 0.95 and price > previous_close
                entry_reason = f"RSI {current_rsi:.1f} ≤ {threshold:.1f}, 20일선 대비 5% 하락 후 반등"

        if not entry_met:
            fired = target.setdefault("firedSignals", [])
            if "entry_blocked" in fired:
                fired.remove("entry_blocked")

        if entry_met and "entry" not in target.get("firedSignals", []):
            safety_allowed = True
            if parameters["safetyMode"] < 60:
                symbol = benchmark_for(target["ticker"])
                benchmark = benchmarks.get(symbol)
                if benchmark is None:
                    try:
                        benchmark = await cached_market_snapshot(symbol, snapshot_cache)
                        benchmarks[symbol] = benchmark
                    except Exception:
                        benchmark = None
                safety_allowed = bool(benchmark and benchmark.get("sma200") and benchmark["price"] >= benchmark["sma200"])
            if safety_allowed:
                if "entry_blocked" in target.get("firedSignals", []):
                    target["firedSignals"].remove("entry_blocked")
                await add_event(rule, target, "entry",
                          f"{target['name']} ({target['ticker']}) 진입 조건 충족: {entry_reason}. "
                          f"{parameters['splitCount']}회 분할 계획에 대한 알림입니다.", price)
            else:
                fired = target.setdefault("firedSignals", [])
                if "entry_blocked" not in fired:
                    message = f"{target['ticker']}: 진입 조건은 충족했지만 안전 필터의 200일선 조건 미충족 또는 지수 시세 확인 실패로 알림을 보류했습니다."
                    fired.append("entry_blocked")
                    rule["lastSignal"] = message
                    record_audit_log(
                        rule, target, "entry", "blocked_by_market_filter", message, price,
                        {"entryReason": entry_reason, "benchmark": benchmark_for(target["ticker"]),
                         "safetyMode": parameters["safetyMode"]},
                    )

    rule["updatedAt"] = utc_now()
    write_rule(rule)


async def monitor_loop() -> None:
    while True:
        try:
            benchmarks: Dict[str, dict] = {}
            snapshot_cache: Dict[str, asyncio.Task] = {}
            for rule in read_rules():
                await check_rule(rule, benchmarks, snapshot_cache)
            await refresh_portfolio_quotes(snapshot_cache)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            print(f"Sandbox monitor error: {error}")
        if monitor_wakeup is None:
            await asyncio.sleep(POLL_SECONDS)
            continue
        try:
            await asyncio.wait_for(monitor_wakeup.wait(), timeout=POLL_SECONDS)
            monitor_wakeup.clear()
        except asyncio.TimeoutError:
            pass


def start_monitor() -> None:
    global monitor_task, monitor_wakeup
    if monitor_task is None or monitor_task.done():
        monitor_wakeup = asyncio.Event()
        monitor_task = asyncio.create_task(monitor_loop())


async def stop_monitor() -> None:
    global monitor_task
    if monitor_task is not None:
        monitor_task.cancel()
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        monitor_task = None


@router.get("/rules")
def get_sandbox_rules() -> List[dict]:
    return read_rules()


@router.post("/rules")
async def create_sandbox_rule(payload: SandboxRuleCreate) -> dict:
    if len({target.ticker for target in payload.targets}) != len(payload.targets):
        raise HTTPException(status_code=422, detail="Target tickers must be unique")
    with db_connect() as connection:
        exists = connection.execute("SELECT 1 FROM sandbox_rules WHERE id=?", (payload.id,)).fetchone()
    if exists:
        raise HTTPException(status_code=409, detail="Sandbox rule already exists")
    rule = payload.model_dump()
    rule.update({
        "status": "감시 중",
        "lastSignal": f"첫 시세 확인 대기 중 · 새 룰 등록 시 즉시 확인하고 이후 {POLL_SECONDS // 3600}시간 간격으로 감시합니다.",
        "createdAt": utc_now(), "updatedAt": None,
    })
    rule["targets"] = [
        {**target.model_dump(), "currentPrice": None, "currency": None, "priceTime": None,
         "checkedAt": None, "quoteError": None, "firedSignals": []}
        for target in payload.targets
    ]
    write_rule(rule)
    if monitor_wakeup is not None:
        monitor_wakeup.set()
    return rule


@router.delete("/rules/{rule_id}")
async def delete_sandbox_rule(rule_id: str) -> dict:
    with db_connect() as connection:
        cursor = connection.execute("DELETE FROM sandbox_rules WHERE id=?", (rule_id,))
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Sandbox rule not found")
    if monitor_wakeup is not None:
        monitor_wakeup.set()
    return {"deleted": True, "id": rule_id}


@router.get("/events")
def get_sandbox_events(after_id: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)) -> List[dict]:
    with db_connect() as connection:
        rows = connection.execute(
            "SELECT id, rule_id AS ruleId, ticker, event_type AS eventType, message, price, created_at AS createdAt "
            "FROM sandbox_events WHERE id>? ORDER BY id ASC LIMIT ?", (after_id, limit)
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/audit")
def get_sandbox_audit_logs(limit: int = Query(50, ge=1, le=500)) -> List[dict]:
    with db_connect() as connection:
        rows = connection.execute(
            """SELECT id, rule_id AS ruleId, rule_name AS ruleName, ticker, ticker_name AS tickerName,
            signal_type AS signalType, decision, message, price, details, created_at AS createdAt
            FROM sandbox_audit_logs ORDER BY id DESC LIMIT ?""", (limit,)
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/backup")
def export_sandbox_backup() -> dict:
    with db_connect() as connection:
        rules = connection.execute("SELECT data FROM sandbox_rules ORDER BY rowid").fetchall()
        events = connection.execute(
            "SELECT id, rule_id AS ruleId, ticker, event_type AS eventType, message, price, created_at AS createdAt "
            "FROM sandbox_events ORDER BY id"
        ).fetchall()
        audit_logs = connection.execute(
            """SELECT id, rule_id AS ruleId, rule_name AS ruleName, ticker, ticker_name AS tickerName,
            signal_type AS signalType, decision, message, price, details, event_id AS eventId, created_at AS createdAt
            FROM sandbox_audit_logs ORDER BY id"""
        ).fetchall()
    return {
        "version": 1,
        "exportedAt": utc_now(),
        "rules": [json.loads(row["data"]) for row in rules],
        "events": [dict(row) for row in events],
        "auditLogs": [dict(row) for row in audit_logs],
    }


@router.post("/restore")
def restore_sandbox_backup(payload: SandboxRestoreRequest) -> dict:
    with db_connect() as connection:
        counts = [
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("sandbox_rules", "sandbox_events", "sandbox_audit_logs")
        ]
        if any(counts):
            raise HTTPException(status_code=409, detail="복원 대상 데이터베이스가 비어 있지 않습니다.")

        connection.executemany(
            "INSERT INTO sandbox_rules(id, data) VALUES(?, ?)",
            [(rule["id"], json.dumps(rule, ensure_ascii=False)) for rule in payload.rules],
        )
        connection.executemany(
            """INSERT INTO sandbox_events(id, rule_id, ticker, event_type, message, price, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)""",
            [(event.get("id"), event["ruleId"], event["ticker"], event["eventType"], event["message"],
              event.get("price", 0), event["createdAt"]) for event in payload.events],
        )
        connection.executemany(
            """INSERT INTO sandbox_audit_logs
            (id, rule_id, rule_name, ticker, ticker_name, signal_type, decision, message, price, details, event_id, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(log.get("id"), log["ruleId"], log["ruleName"], log["ticker"], log["tickerName"],
              log["signalType"], log["decision"], log["message"], log.get("price"), log.get("details", "{}"),
              log.get("eventId"), log["createdAt"]) for log in payload.auditLogs],
        )
    if monitor_wakeup is not None:
        monitor_wakeup.set()
    return {"restored": True, "rules": len(payload.rules), "events": len(payload.events), "auditLogs": len(payload.auditLogs)}


@router.post("/test-notification")
async def send_test_notification() -> dict:
    rules = read_rules()
    rule = rules[0] if rules else {"id": "__system__", "name": "알림 테스트", "parameters": {}}
    target = rule["targets"][0] if rule.get("targets") else {"ticker": "TEST", "name": "샌드박스 알림"}
    message = "테스트 알림입니다. 실제 매매 신호나 주문이 아닙니다."
    created_at = utc_now()
    with db_connect() as connection:
        cursor = connection.execute(
            """INSERT INTO sandbox_events(rule_id, ticker, event_type, message, price, created_at)
            VALUES(?, ?, 'test', ?, ?, ?)""",
            (rule["id"], target["ticker"], message, float(target.get("currentPrice") or 0), created_at),
        )
        event_id = cursor.lastrowid
    record_audit_log(rule, target, "test", "notification_queued", message,
                     float(target.get("currentPrice") or 0), {"test": True}, event_id)
    delivery = await asyncio.to_thread(send_telegram_notification, message)
    await asyncio.to_thread(update_event_delivery, int(event_id), delivery)
    return {"id": event_id, "ruleId": rule["id"], "ticker": target["ticker"], "eventType": "test",
            "message": message, "price": float(target.get("currentPrice") or 0), "createdAt": created_at,
            "delivery": delivery}


@router.get("/config")
def get_sandbox_config() -> dict:
    return {"pollSeconds": POLL_SECONDS, "quoteSource": "Yahoo Finance chart data"}


@router.post("/backtest")
async def create_backtest(payload: BacktestRequest) -> dict:
    return await run_backtest(payload)
