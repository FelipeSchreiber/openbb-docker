from __future__ import annotations

import io
import os
import zipfile
from datetime import datetime
import re
from typing import Any

import pandas as pd
import requests
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from broadcast_adapter import router as broadcast_router

app = FastAPI(
    title="OpenBB Brazilian Data API",
    version="0.1.0",
    description=(
        "Open API adapters for Brazilian public data: IBGE, Banco Central do Brasil, "
        "CVM public datasets and configurable ANBIMA and Broadcast Datafeed access. Provider availability "
        "and licensing remain subject to each upstream source."
    ),
)
app.include_router(broadcast_router)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "openbb-brazil-data-api/0.1 (+https://github.com/FelipeSchreiber/openbb-docker)"})
TIMEOUT = (5, 45)
MAX_CSV_BYTES = int(os.getenv("MAX_CSV_BYTES", str(50 * 1024 * 1024)))
IDENTIFIER_COLUMNS = {"CNPJ_FUNDO": "string", "CNPJ_CIA": "string", "CNPJ_FUNDO_CLASSE": "string", "CD_CVM": "string"}


def valid_periods(value: str) -> bool:
    return value == "all" or bool(re.fullmatch(r"\d{6}(?:-\d{6})?", value))


def valid_date(value: str, fmt: str) -> bool:
    try:
        datetime.strptime(value, fmt)
        return True
    except ValueError:
        return False


def get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    try:
        response = SESSION.get(url, params=params, timeout=TIMEOUT)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Upstream request failed: {exc}") from exc


def get_csv(url: str, params: dict[str, Any] | None = None, sep: str = ";") -> list[dict[str, Any]]:
    try:
        response = SESSION.get(url, params=params, timeout=TIMEOUT, stream=True)
        response.raise_for_status()
        content = response.content
        if len(content) > MAX_CSV_BYTES:
            raise HTTPException(status_code=413, detail="Upstream dataset exceeds MAX_CSV_BYTES")
        # CVM's legacy CSV files commonly use Latin-1 and semicolon separators.
        frame = pd.read_csv(io.BytesIO(content), sep=sep, encoding="latin-1", low_memory=False, dtype=IDENTIFIER_COLUMNS)
        frame = frame.astype(object).where(pd.notna(frame), None)
        return frame.to_dict(orient="records")
    except HTTPException:
        raise
    except (requests.RequestException, pd.errors.ParserError, UnicodeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"Could not retrieve/parse upstream dataset: {exc}") from exc


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "openbb-brazil-data-api"}


@app.get("/ibge/indicadores/{indicator_id}")
def ibge_indicator(
    indicator_id: str,
    localidades: str = Query("N1[all]", description="IBGE locality query, e.g. N1[all] or N3[all]"),
    periodos: str = Query("all"),
) -> Any:
    if not indicator_id.isdigit() or not valid_periods(periodos):
        raise HTTPException(status_code=400, detail="indicator_id or periodos is invalid")
    url = f"https://servicodados.ibge.gov.br/api/v3/agregados/{indicator_id}/periodos/{periodos}/variaveis"
    return get_json(url, {"localidades": localidades})


@app.get("/ibge/agregados")
def ibge_aggregates(search: str = Query("", max_length=120), limit: int = Query(50, ge=1, le=200)) -> Any:
    data = get_json("https://servicodados.ibge.gov.br/api/v3/agregados")
    if search:
        data = [row for row in data if search.casefold() in str(row.get("nome", "")).casefold()]
    return data[:limit]



@app.get("/ibge/series/{aggregate_id}/{variable_id}")
def ibge_series(
    aggregate_id: str,
    variable_id: str,
    localidades: str = Query("N1[all]"),
    periodos: str = Query("all"),
) -> Any:
    if not aggregate_id.isdigit() or not variable_id.isdigit() or not valid_periods(periodos):
        raise HTTPException(status_code=400, detail="aggregate_id, variable_id or periodos is invalid")
    return get_json(
        f"https://servicodados.ibge.gov.br/api/v3/agregados/{aggregate_id}/periodos/{periodos}/variaveis/{variable_id}",
        {"localidades": localidades},
    )

@app.get("/bacen/sgs/{series_code}")
def bacen_sgs(
    series_code: int,
    start: str = Query(..., description="DD/MM/YYYY"),
    end: str = Query(..., description="DD/MM/YYYY"),
) -> Any:
    if series_code <= 0 or not valid_date(start, "%d/%m/%Y") or not valid_date(end, "%d/%m/%Y"):
        raise HTTPException(status_code=400, detail="series_code and dates must be valid")
    return get_json(
        f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_code}/dados",
        {"formato": "json", "dataInicial": start, "dataFinal": end},
    )


@app.get("/bacen/ptax")
def bacen_ptax(
    currency: str = Query("USD", min_length=3, max_length=3),
    date: str = Query(..., description="MM-DD-YYYY"),
) -> Any:
    if not re.fullmatch(r"[A-Za-z]{3}", currency) or not valid_date(date, "%m-%d-%Y"):
        raise HTTPException(status_code=400, detail="currency or date is invalid")
    url = (
        "https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/"
        "CotacaoMoedaDia(moeda=@moeda,dataCotacao=@dataCotacao)"
    )
    return get_json(url, {"@moeda": f"'{currency.upper()}'", "@dataCotacao": f"'{date}'", "$format": "json"})


@app.get("/cvm/funds/cadastro")
def cvm_fund_registry() -> list[dict[str, Any]]:
    url = "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi.csv"
    return get_csv(url)


@app.get("/cvm/funds/information/{year}/{month}")
def cvm_fund_information(
    year: int,
    month: int,
    limit: int = Query(5000, ge=1, le=50000),
) -> list[dict[str, Any]]:
    if year < 2000 or year > 2100 or month < 1 or month > 12:
        raise HTTPException(status_code=400, detail="Invalid year or month")
    filename = f"inf_diario_fi_{year}{month:02d}.zip"
    url = f"https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/{filename}"
    return get_zip_csv(url, filename_prefix="inf_diario_fi_", limit=limit)


@app.get("/cvm/company/{dataset}/{year}/{statement}")
def cvm_company_dataset(
    dataset: str,
    year: int,
    statement: str,
    scope: str = Query("con", pattern="^(con|ind)$"),
    limit: int = Query(5000, ge=1, le=50000),
) -> list[dict[str, Any]]:
    kind = dataset.upper()
    statement = statement.upper()
    if kind not in {"DFP", "ITR"}:
        raise HTTPException(status_code=400, detail="dataset must be DFP or ITR")
    allowed = {"BPA", "BPAC", "BPP", "BPPC", "DRE", "DRA", "DFC_MD", "DFC_MI", "DMPL", "DVA"}
    if statement not in allowed or year < 2000 or year > 2100:
        raise HTTPException(status_code=400, detail="Unsupported statement or year")
    filename = f"{kind.lower()}_cia_aberta_{year}.zip"
    url = f"https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/{kind}/DADOS/{filename}"
    prefix = f"{kind.lower()}_cia_aberta_{statement}_{scope}_{year}.csv"
    return get_zip_csv(url, filename_prefix=prefix, limit=limit)


def get_zip_csv(url: str, filename_prefix: str, limit: int) -> list[dict[str, Any]]:
    try:
        response = SESSION.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        content = response.content
        if len(content) > MAX_CSV_BYTES:
            raise HTTPException(status_code=413, detail="Upstream ZIP exceeds MAX_CSV_BYTES")
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            candidates = [name for name in archive.namelist() if name.lower().endswith(".csv")
                          and filename_prefix.lower() in name.lower()]
            if not candidates:
                raise HTTPException(status_code=404, detail="CSV dataset not found in CVM archive")
            with archive.open(candidates[0]) as stream:
                frame = pd.read_csv(stream, sep=";", encoding="latin-1", low_memory=False, nrows=limit, dtype=IDENTIFIER_COLUMNS)
        frame = frame.astype(object).where(pd.notna(frame), None)
        return frame.to_dict(orient="records")
    except HTTPException:
        raise
    except (requests.RequestException, zipfile.BadZipFile, pd.errors.ParserError, UnicodeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"Could not retrieve/parse CVM archive: {exc}") from exc


@app.get("/anbima/status")
def anbima_status() -> dict[str, Any]:
    base = os.getenv("ANBIMA_API_BASE_URL", "").rstrip("/")
    return {
        "configured": bool(base),
        "api_base_url_configured": bool(base),
        "authentication_configured": bool(os.getenv("ANBIMA_API_TOKEN")),
        "message": (
            "ANBIMA access is configured; endpoints depend on the API product and entitlement."
            if base else
            "No public, unrestricted ANBIMA API base URL is assumed. Configure an entitled "
            "ANBIMA API endpoint and token in environment variables."
        ),
    }


@app.get("/anbima/{resource_path:path}")
async def anbima_proxy(resource_path: str, request: Request) -> Any:
    base = os.getenv("ANBIMA_API_BASE_URL", "").rstrip("/")
    token = os.getenv("ANBIMA_API_TOKEN", "")
    if not base:
        raise HTTPException(status_code=503, detail="Set ANBIMA_API_BASE_URL for an entitled ANBIMA API")
    if resource_path.startswith("/") or ".." in resource_path or "://" in resource_path:
        raise HTTPException(status_code=400, detail="Invalid ANBIMA resource path")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = SESSION.get(f"{base}/{resource_path}", params=dict(request.query_params), headers=headers, timeout=TIMEOUT)
        response.raise_for_status()
        return JSONResponse(content=response.json())
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"ANBIMA upstream request failed: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="ANBIMA endpoint did not return JSON") from exc
