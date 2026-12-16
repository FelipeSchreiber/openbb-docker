from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime, time
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

router = APIRouter(prefix="/broadcast", tags=["Broadcast Datafeed"])
ORIGIN = "https://svc.aebroadcast.com.br"
AUTH = "/authentication/v1/"
HISTORY = "/stock/v1/historical/symbol"
MARKET_ZONE = ZoneInfo("America/Sao_Paulo")
MAX_BYTES = 8 * 1024 * 1024
SESSION_LOCK = Lock()


class Bar(BaseModel):
    symbol: str
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None


class HistoricalResponse(BaseModel):
    provider: str = "broadcast"
    results: list[Bar]


class UpstreamError(Exception):
    def __init__(self, status: int = 502):
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _request(method: str, path: str, payload=None, token=None, session_id=None):
    # All paths originate in this module; never redirect credentials or accept caller URLs.
    headers = {"Accept": "application/json", "User-Agent": "openbb-brazil-data-api"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if session_id is not None:
        headers["x-session-id"] = session_id
    request = Request(ORIGIN + path, data=data, headers=headers, method=method)
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise UpstreamError()
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise UpstreamError()
        return result
    except HTTPError as exc:
        exc.close()
        raise UpstreamError(exc.code) from None
    except (URLError, OSError, ValueError, UnicodeError):
        raise UpstreamError() from None


def _field(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,16384}", value):
        raise UpstreamError()
    return value


def _num(value) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("not a finite number")
    return float(value)


def _normalize(data: dict, symbol: str, start: date, end: date) -> list[Bar]:
    rows = data.get("data")
    if data.get("success") is not True or not isinstance(rows, list):
        raise UpstreamError()
    # A resolved symbol code is supplied in the documented historical response.
    metadata = data.get("symbol")
    if rows and (not isinstance(metadata, dict) or metadata.get("code") != symbol):
        raise UpstreamError()
    by_day = {}
    try:
        for row in rows:
            timestamp = row["unixTime"]
            if isinstance(timestamp, bool) or not isinstance(timestamp, int):
                raise ValueError("invalid epoch timestamp")
            day = datetime.fromtimestamp(timestamp / 1000, MARKET_ZONE).date()
            if not start <= day <= end:
                continue
            o, h, l, c = (_num(row[key]) for key in ("open", "high", "low", "close"))
            # API reports turnover as 'volume'; map 'quantity' to OpenBB volume instead.
            quantity = row.get("quantity")
            quantity = _num(quantity) if quantity is not None else None
            if (min(o, h, l, c) <= 0 or l > min(o, c) or h < max(o, c)
                    or (quantity is not None and quantity < 0) or day in by_day):
                raise ValueError("invalid or duplicate bar")
            by_day[day] = Bar(symbol=symbol, date=day, open=o, high=h, low=l, close=c, volume=quantity)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise UpstreamError() from None
    return [by_day[day] for day in sorted(by_day)]


def _credentials() -> dict[str, str]:
    return {
        "applicationId": os.getenv("BROADCAST_APPLICATION_ID", ""),
        "login": os.getenv("BROADCAST_LOGIN", ""),
        "password": os.getenv("BROADCAST_PASSWORD", ""),
    }


def _history(symbol: str, start: date, end: date, credentials: dict[str, str]) -> list[Bar]:
    login = _request("POST", AUTH + "login", credentials)
    token = _field(login, "token")
    session = _field(login, "sessionId")
    try:
        refresh = _field(login, "refreshToken")
        payload = {
            "symbol": symbol,
            "begin": int(datetime.combine(start, time.min, MARKET_ZONE).timestamp() * 1000),
            "end": int(datetime.combine(end, time(23, 59, 59, 999000), MARKET_ZONE).timestamp() * 1000),
            "resolution": "D",
        }
        try:
            response = _request("POST", HISTORY, payload, token)
        except UpstreamError as exc:
            if exc.status != 401:
                raise
            renewed = _request("POST", AUTH + "refresh", {"token": token, "refreshToken": refresh})
            new_token, _ = _field(renewed, "token"), _field(renewed, "refreshToken")
            token = new_token
            response = _request("POST", HISTORY, payload, token)
        return _normalize(response, symbol, start, end)
    finally:
        try:
            _request("GET", AUTH + "logout", token=token, session_id=session)
        except UpstreamError:
            # Logout is best effort; a failed logout must not hide the operation status.
            pass


@router.get("/status")
def status():
    return {"configured": all(_credentials().values()), "provider": "broadcast"}


@router.get("/equity/price/historical")
def historical(response: Response, symbol: str, start_date: date, end_date: date) -> HistoricalResponse:
    response.headers["Cache-Control"] = "no-store"
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._@-]{0,31}", symbol):
        raise HTTPException(422, "Invalid Broadcast symbol")
    if end_date < start_date or (end_date - start_date).days > 3660:
        raise HTTPException(422, "Invalid date range (at most 3661 calendar days)")
    credentials = _credentials()
    if not all(credentials.values()):
        raise HTTPException(503, "Broadcast Datafeed is not configured")
    if not SESSION_LOCK.acquire(blocking=False):
        raise HTTPException(429, "Another Broadcast request is in progress")
    try:
        return HistoricalResponse(results=_history(symbol, start_date, end_date, credentials))
    except UpstreamError as exc:
        if exc.status == 429:
            raise HTTPException(503, "Broadcast Datafeed rate limit reached") from None
        raise HTTPException(502, "Broadcast Datafeed rejected the request or returned invalid data") from None
    finally:
        SESSION_LOCK.release()

