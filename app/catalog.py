"""A curated product universe, not a market-cap ranking or investment advice."""

KR = [
    ('005930', '삼성전자', ['SAMSUNG ELECTRONICS']),
    ('000660', 'SK하이닉스', ['SK HYNIX', '하이닉스']),
    ('005380', '현대차', ['현대자동차', 'HYUNDAI MOTOR']),
    ('000270', '기아', ['기아자동차', 'KIA']),
    ('035420', 'NAVER', ['네이버']),
    ('035720', '카카오', ['KAKAO']),
    ('051910', 'LG화학', ['LG CHEM']),
    ('006400', '삼성SDI', ['SAMSUNG SDI']),
    ('373220', 'LG에너지솔루션', ['LG ENERGY SOLUTION']),
    ('207940', '삼성바이오로직스', ['SAMSUNG BIOLOGICS']),
    ('068270', '셀트리온', ['CELLTRION']),
    ('005490', 'POSCO홀딩스', ['포스코홀딩스', 'POSCO HOLDINGS']),
    ('105560', 'KB금융', ['KB금융지주', 'KB FINANCIAL']),
    ('055550', '신한지주', ['신한금융지주', 'SHINHAN']),
    ('086790', '하나금융지주', ['하나금융', 'HANA FINANCIAL']),
    ('012330', '현대모비스', ['HYUNDAI MOBIS']),
    ('066570', 'LG전자', ['LG ELECTRONICS']),
    ('028260', '삼성물산', ['SAMSUNG C&T']),
    ('017670', 'SK텔레콤', ['SK TELECOM']),
    ('030200', 'KT', ['케이티']),
    ('003550', 'LG', ['엘지']),
    ('034020', '두산에너빌리티', ['DOOSAN ENERBILITY']),
    ('012450', '한화에어로스페이스', ['HANWHA AEROSPACE']),
    ('329180', 'HD현대중공업', ['현대중공업', 'HD HYUNDAI HEAVY']),
    ('042700', '한미반도체', ['HANMI SEMICONDUCTOR']),
]
US = [
    ('TSLA', '테슬라', ['TESLA']),
    ('AAPL', '애플', ['APPLE']),
    ('MSFT', '마이크로소프트', ['MICROSOFT']),
    ('NVDA', '엔비디아', ['NVIDIA']),
    ('GOOGL', '알파벳 A', ['ALPHABET A', 'ALPHABET CLASS A', '알파벳A', '구글 A']),
    ('AMZN', '아마존', ['AMAZON']),
    ('META', '메타', ['META PLATFORMS', '메타플랫폼스']),
    ('AVGO', '브로드컴', ['BROADCOM']),
    ('AMD', 'AMD', ['에이엠디', 'ADVANCED MICRO DEVICES']),
    ('INTC', '인텔', ['INTEL']),
    ('MU', '마이크론', ['MICRON']),
    ('PLTR', '팔란티어', ['PALANTIR']),
    ('NFLX', '넷플릭스', ['NETFLIX']),
    ('ORCL', '오라클', ['ORACLE']),
    ('CRM', '세일즈포스', ['SALESFORCE']),
    ('ADBE', '어도비', ['ADOBE']),
    ('CSCO', '시스코', ['CISCO']),
    ('JPM', 'JP모건체이스', ['JP모건', 'JPMORGAN', 'JPMORGAN CHASE']),
    ('V', '비자', ['VISA']),
    ('MA', '마스터카드', ['MASTERCARD']),
    ('BRK.B', '버크셔 해서웨이 B', ['BRK-B', '버크셔해서웨이B', 'BERKSHIRE HATHAWAY B']),
    ('WMT', '월마트', ['WALMART']),
    ('COST', '코스트코', ['COSTCO']),
    ('KO', '코카콜라', ['COCA COLA', 'COCA-COLA']),
    ('LLY', '일라이릴리', ['일라이 릴리', 'ELI LILLY']),
]
CATALOG = tuple(dict(symbol=symbol, name=name, region=region,
                     currency='KRW' if region == 'KR' else 'USD',
                     ticker=symbol + '.KS' if region == 'KR' else symbol.replace('.', '-'),
                     aliases=aliases)
                for region, rows in [('KR', KR), ('US', US)] for symbol, name, aliases in rows)
BY_SYMBOL = {stock['symbol']: stock for stock in CATALOG}
STOCKS = {stock['symbol']: stock['name'] for stock in CATALOG}


def supported_symbol(value):
    if not isinstance(value, str):
        raise ValueError('지원 종목 목록에서 선택해 주세요.')
    symbol = value.strip().upper().replace('BRK-B', 'BRK.B')
    if symbol not in BY_SYMBOL:
        raise ValueError('현재는 국내 25개·미국 25개 지원 종목에만 룰을 설정할 수 있습니다.')
    return symbol
