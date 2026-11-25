import os
import re
import base64
import hashlib
import hmac
import json
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

# Load the ignored local secrets file without overriding an explicitly set env var.
local_env_file = Path(__file__).with_name(".env.local")
if local_env_file.exists():
    for line in local_env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator:
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

from sandbox_monitor import (
    db_connect,
    get_portfolio_market_snapshot,
    refresh_portfolio_quotes,
    router as sandbox_router,
    start_monitor,
    stop_monitor,
)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_CLIENT = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
APP_ENV = os.getenv("APP_ENV", "development").lower()
APP_LOGIN_PASSWORD = os.getenv("APP_LOGIN_PASSWORD")
APP_SESSION_SECRET = os.getenv("APP_SESSION_SECRET")
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30
login_attempts: Dict[str, List[float]] = {}

if APP_ENV == "production":
    if not APP_LOGIN_PASSWORD:
        raise RuntimeError("APP_LOGIN_PASSWORD must be set in production")
    if len(APP_LOGIN_PASSWORD) < 16:
        raise RuntimeError("APP_LOGIN_PASSWORD must be at least 16 characters in production")
    if not APP_SESSION_SECRET:
        raise RuntimeError("APP_SESSION_SECRET must be set in production")
    if len(APP_SESSION_SECRET) < 32:
        raise RuntimeError("APP_SESSION_SECRET must be at least 32 characters in production")


def issue_session_token() -> str:
    issued_at = str(int(time.time()))
    payload = f"{issued_at}.{secrets.token_urlsafe(24)}"
    signature = hmac.new(APP_SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).digest()
    encoded_payload = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    encoded_signature = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    return f"{encoded_payload}.{encoded_signature}"


def is_valid_session_token(token: str) -> bool:
    if not APP_SESSION_SECRET:
        return False
    try:
        encoded_payload, separator, encoded_signature = token.partition(".")
        if not separator:
            return False
        payload_bytes = base64.urlsafe_b64decode((encoded_payload + "=" * (-len(encoded_payload) % 4)).encode())
        signature = base64.urlsafe_b64decode((encoded_signature + "=" * (-len(encoded_signature) % 4)).encode())
        payload = payload_bytes.decode()
        issued_at = int(payload.split(".", 1)[0])
        expected = hmac.new(APP_SESSION_SECRET.encode(), payload_bytes, hashlib.sha256).digest()
        return hmac.compare_digest(signature, expected) and 0 <= time.time() - issued_at <= SESSION_TTL_SECONDS
    except (ValueError, UnicodeDecodeError):
        return False

@asynccontextmanager
async def lifespan(app: FastAPI):
    start_monitor()
    try:
        yield
    finally:
        await stop_monitor()
        if GEMINI_CLIENT is not None:
            await GEMINI_CLIENT.aio.aclose()
            GEMINI_CLIENT.close()


app = FastAPI(title="Fintech Sandbox Lightweight Backend", lifespan=lifespan)
app.include_router(sandbox_router)


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class PortfolioStock(BaseModel):
    id: str
    ticker: str
    name: str
    weight: float
    sector: str
    buyPrice: float
    currentPrice: float
    quantity: Optional[float] = Field(default=None, ge=0)
    registeredAt: Optional[str] = None
    priceTime: Optional[str] = None
    quoteError: Optional[str] = None
    currency: Optional[str] = None
    sourceCurrency: Optional[str] = None
    fxRate: Optional[float] = Field(default=None, gt=0)


class PortfolioRecord(BaseModel):
    id: str
    name: str
    captureCount: int = 0
    isUploaded: bool = False
    stocks: List[PortfolioStock] = Field(default_factory=list, max_length=500)


class PortfolioState(BaseModel):
    portfolios: List[PortfolioRecord] = Field(default_factory=list, max_length=100)
    selectedPortfolioId: Optional[str] = None


@app.get("/api/auth/config")
def auth_config():
    return {"required": bool(APP_LOGIN_PASSWORD)}


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    if not APP_LOGIN_PASSWORD:
        return {"required": False, "accessToken": None}
    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    recent_attempts = [attempt for attempt in login_attempts.get(client_ip, []) if now - attempt < 300]
    if len(recent_attempts) >= 5:
        login_attempts[client_ip] = recent_attempts
        raise HTTPException(status_code=429, detail="로그인 시도가 많습니다. 5분 후 다시 시도하세요.")
    if not hmac.compare_digest(payload.password, APP_LOGIN_PASSWORD):
        recent_attempts.append(now)
        login_attempts[client_ip] = recent_attempts
        raise HTTPException(status_code=401, detail="비밀번호가 올바르지 않습니다.")
    login_attempts.pop(client_ip, None)
    return {"required": True, "accessToken": issue_session_token(), "expiresIn": SESSION_TTL_SECONDS}


@app.get("/api/auth/session")
def check_session():
    return {"valid": True}


@app.get("/api/health")
def health_check():
    return {"status": "ok", "authRequired": bool(APP_LOGIN_PASSWORD)}


@app.get("/api/portfolio", response_model=PortfolioState)
def get_portfolio_state():
    with db_connect() as connection:
        row = connection.execute("SELECT data FROM app_state WHERE key='portfolio'").fetchone()
    return json.loads(row["data"]) if row else PortfolioState()


@app.get("/api/market/quote/{ticker}")
async def get_market_quote(ticker: str):
    normalized = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9.^=_-]{1,24}", normalized):
        raise HTTPException(status_code=422, detail="올바른 종목 코드가 아닙니다.")
    if normalized == "CASH":
        return {
            "ticker": normalized, "price": 1, "currency": "KRW",
            "sourceCurrency": "KRW", "fxRate": 1, "priceTime": None,
        }
    try:
        snapshot = await get_portfolio_market_snapshot(normalized, {})
    except Exception as error:
        raise HTTPException(status_code=502, detail=f"{normalized} 시세를 확인하지 못했습니다: {type(error).__name__}") from error
    return {
        "ticker": normalized,
        "price": snapshot["price"],
        "currency": snapshot["currency"],
        "sourceCurrency": snapshot["sourceCurrency"],
        "fxRate": snapshot["fxRate"],
        "priceTime": snapshot["priceTime"],
    }


@app.put("/api/portfolio", response_model=PortfolioState)
def save_portfolio_state(payload: PortfolioState):
    if not payload.portfolios:
        raise HTTPException(status_code=422, detail="At least one portfolio is required")
    portfolio_ids = [portfolio.id for portfolio in payload.portfolios]
    if len(set(portfolio_ids)) != len(portfolio_ids):
        raise HTTPException(status_code=422, detail="Portfolio IDs must be unique")
    state = payload.model_dump()
    if state["selectedPortfolioId"] not in portfolio_ids:
        state["selectedPortfolioId"] = portfolio_ids[0]
    with db_connect() as connection:
        connection.execute(
            "INSERT INTO app_state(key, data) VALUES('portfolio', ?) "
            "ON CONFLICT(key) DO UPDATE SET data=excluded.data",
            (json.dumps(state, ensure_ascii=False),),
        )
    return state


@app.post("/api/portfolio/refresh-prices", response_model=PortfolioState)
async def refresh_portfolio_prices_endpoint():
    await refresh_portfolio_quotes({})
    return get_portfolio_state()


@app.middleware("http")
async def require_private_beta_session(request: Request, call_next):
    public_paths = {"/api/health", "/api/auth/config", "/api/auth/login"}
    if APP_LOGIN_PASSWORD and request.url.path.startswith("/api/") and request.url.path not in public_paths:
        if request.method != "OPTIONS":
            authorization = request.headers.get("authorization", "")
            scheme, _, token = authorization.partition(" ")
            if scheme.lower() != "bearer" or not is_valid_session_token(token):
                return JSONResponse(status_code=401, content={"detail": "로그인이 필요하거나 세션이 만료되었습니다."})
    return await call_next(request)

cors_origins = [origin.strip() for origin in os.getenv(
    "CORS_ORIGINS", "http://localhost:8081,http://127.0.0.1:8081"
).split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- 데이터 모델 정의 ---
class StockItem(BaseModel):
    id: str
    ticker: str
    name: str
    weight: float
    sector: str
    buyPrice: float
    currentPrice: float
    quantity: Optional[float] = None

class OcrRequest(BaseModel):
    base64Image: str
    mimeType: Optional[str] = "image/jpeg"

class LeaderboardItem(BaseModel):
    id: str
    author: str
    title: str
    targetTicker: str
    summaryTag: str
    forwardReturn: float
    mdd: float
    winRate: float
    trackedDays: int
    forks: int
    likes: int
    isLiked: Optional[bool] = False

class LikeRequest(BaseModel):
    userId: Optional[str] = "me"

# --- 인메모리 랭킹 저장소 ---
INITIAL_LEADERBOARD = [
    {
        "id": "rule-01",
        "author": "헤지펀드개미",
        "title": "TQQQ 3분할 역추세 방어형",
        "targetTicker": "TQQQ",
        "summaryTag": "눌림목반등 · 3회분할 · 안전모드",
        "forwardReturn": 18.4,
        "mdd": 7.2,
        "winRate": 78,
        "trackedDays": 45,
        "forks": 128,
        "likes": 64,
        "isLiked": False,
    },
    {
        "id": "rule-02",
        "author": "알고리즘초보",
        "title": "삼성전자 안정적 스윙 매매",
        "targetTicker": "삼성전자",
        "summaryTag": "RSI탈출 · 2회분할 · 칼손절",
        "forwardReturn": 9.1,
        "mdd": 3.8,
        "winRate": 83,
        "trackedDays": 60,
        "forks": 84,
        "likes": 89,
        "isLiked": False,
    },
]
leaderboard_db: List[dict] = list(INITIAL_LEADERBOARD)


# --- 1. Vision OCR 엔드포인트 ---
@app.post("/api/portfolio/ocr", response_model=List[StockItem])
async def parse_portfolio_screenshot(req: OcrRequest):
    try:
        if GEMINI_CLIENT is None:
            raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured")

        # base64 헤더 제거 (data:image/...;base64, 접두사 대응)
        raw_b64 = req.base64Image
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",")[1]

        image_bytes = base64.b64decode(raw_b64)

        prompt = """
        You are a financial portfolio OCR analyzer.
        Analyze this screenshot of a stock broker account (e.g. Toss, Kiwoom, Korea Investment, Robinhood).
        Extract all held stock assets and cash balances.
        
        Return a JSON list adhering strictly to this schema:
        [
          {
            "id": "unique-string",
            "ticker": "string (e.g. 005930.KS, TQQQ, CASH)",
            "name": "string (e.g. 삼성전자, ProShares UltraPro QQQ, 원화예수금)",
            "weight": number (percentage between 0 and 100. If missing, approximate proportional to value),
            "sector": "string (e.g. IT/반도체, 기술/레버리지, 현금, 기타)",
            "buyPrice": number (average buy price in local currency, fallback to current price if missing),
            "currentPrice": number (current market price),
            "quantity": number (share count, if visible)
          }
        ]
        
        Rules:
        - If weights do not sum up to 100%, normalize them approximately.
        - Ensure numeric fields (weight, buyPrice, currentPrice) contain numbers only without commas or currency symbols.
        - If no ticker is visible, infer standard ticker from name (e.g. 삼성전자 -> 005930.KS).
        - If no broker account or holdings are visible, return an empty JSON array. Do not invent assets or prices.
        """

        response = await GEMINI_CLIENT.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=[
                prompt,
                types.Part.from_bytes(
                    data=image_bytes,
                    mime_type=req.mimeType or "image/jpeg",
                ),
            ],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )

        parsed_data = json.loads(response.text)
        
        # ID 누락 방지 및 필드 보정
        stocks = []
        for idx, item in enumerate(parsed_data):
            stocks.append(StockItem(
                id=item.get("id") or f"stock-ocr-{idx}-{int(os.times().elapsed * 1000)}",
                ticker=str(item.get("ticker", "UNKNOWN")),
                name=str(item.get("name", "자산")),
                weight=float(item.get("weight", 10.0)),
                sector=str(item.get("sector", "기타")),
                buyPrice=float(item.get("buyPrice", 0.0)),
                currentPrice=float(item.get("currentPrice", item.get("buyPrice", 0.0))),
                quantity=float(item["quantity"]) if item.get("quantity") is not None else None,
            ))
        return stocks

    except HTTPException:
        raise
    except Exception as e:
        print(f"OCR Error: {e}")
        raise HTTPException(status_code=502, detail=f"Gemini Vision request failed: {str(e)}")


# --- 2. 랭킹 리더보드 엔드포인트 ---
@app.get("/api/leaderboard", response_model=List[LeaderboardItem])
def get_leaderboard():
    return leaderboard_db

@app.post("/api/leaderboard", response_model=LeaderboardItem)
def create_leaderboard_entry(item: LeaderboardItem):
    entry = item.model_dump()
    # 최신 등록 항목을 리스트 맨 앞에 삽입
    leaderboard_db.insert(0, entry)
    return entry

@app.post("/api/leaderboard/{item_id}/like")
def toggle_like(item_id: str):
    for entry in leaderboard_db:
        if entry["id"] == item_id:
            currently_liked = entry.get("isLiked", False)
            entry["isLiked"] = not currently_liked
            entry["likes"] = entry["likes"] - 1 if currently_liked else entry["likes"] + 1
            return {"id": item_id, "likes": entry["likes"], "isLiked": entry["isLiked"]}
    raise HTTPException(status_code=404, detail="Item not found")


web_directory = Path(__file__).with_name("dist")
if web_directory.is_dir():
    app.mount("/", StaticFiles(directory=web_directory, html=True), name="web")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
