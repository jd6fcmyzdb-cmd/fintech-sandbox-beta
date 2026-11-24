"""Factual weekly counts and clearly labelled observation timestamps."""
from datetime import datetime
from zoneinfo import ZoneInfo

WEEKLY_ID_BASE = 1 << 62


def korea_time(stamp):
    return datetime.fromtimestamp(stamp, ZoneInfo('Asia/Seoul')).strftime('%m/%d %H:%M:%S KST')


def alert_message(alert, name, kind_name):
    if alert['kind'] == 'indicators':
        detail = alert['details']
        return (f"{name} · {detail['description']}\n관측 {detail['readings']}\n"
                f"일봉 기준 {detail['snapshot']['day']} · 종가 {alert['price']}\n"
                f"서버 조건 확인 {korea_time(alert['created'])}")
    label = '시세 봉 기준' if alert['source'] == 'yahoo' else '가격 관측 시각'
    suffix = ' · 5분봉' if alert['source'] == 'yahoo' else ''
    return (f"{name} · {kind_name} 조건 충족\n관측 {alert['price']} · 기준 {alert['threshold']}\n"
            f"{label} {korea_time(alert['timestamp'])}{suffix}\n"
            f"서버 조건 확인 {korea_time(alert['created'])}")
