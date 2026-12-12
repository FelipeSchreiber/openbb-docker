from __future__ import annotations

import io
import os
from typing import Any

import pandas as pd
import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

app = FastAPI(
    title="OpenBB Brazilian Data API",
    version="0.1.0",
    description=(
        "Open API adapters for Brazilian public data: IBGE, Banco Central do Brasil, "
        "CVM public datasets and configurable ANBIMA data access. Provider availability "
        "and licensing remain subject to each upstream source."
    ),
)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "openbb-brazil-data-api/0.1 (+https://github.com/FelipeSchreiber/openbb-docker)"})
TIMEOUT = (5, 45)
MAX_CSV_BYTES = int(os.getenv("MAX_CSV_BYTES", str(50 * 1024 * 1024)))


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
        frame = pd.read_csv(io.BytesIO(content), sep=sep, encoding="latin-1", low_memory=False)
        frame = frame.where(pd.notna(frame), None)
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
    if not indicator_id.isdigit():
        raise HTTPException(status_code=400, detail="indicator_id must be numeric")
    url = f"https://servicodados.ibge.gov.br/api/v3/agregados/{indicator_id}/ periodos/{periodos}/variaveis"
    url = url.replace(" ", "")
    return get_json(url, {"localidades": localidades})


@app.get("/ibge/agregados")
def ibge_aggregates(search: str = Query("", max_length=120), limit: int = Query(50, ge=1, le=200)) -> Any:
    data = get_json("https://servicodados.ibge.gov.br/api/v3/agregados")
    if search:
        data = [row for row in data if search.casefold() in str(row.get("nome", "")).casefold()]
    return data[:limit]


@app.get("/bacen/sgs/{series_code}")
def bacen_sgs(
    series_code: int,
    start: str = Query(..., description="DD/MM/YYYY"),
    end: str = Query(..., description="DD/MM/YYYY"),
) -> Any:
    return get_json(
        f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_code}/dados",
        {"formato": "json", "dataInicial": start, "dataFinal": end},
    )


@app.get("/bacen/ptax")
def bacen_ptax(
    currency: str = Query("USD", min_length=3, max_length=3),
    date: str = Query(..., description="MM-DD-YYYY"),
) -> Any:
    if not currency.isalpha():
        raise HTTPException(status_code=400, detail="currency must be a three-letter code")
    url = (
        "https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/"
        f"CotacaoMoedaDia(moeda=@moeda,dataCotacao=@dataCotacao)?"
        f"@moeda='{currency.upper()}'&@dataCotacao='{date}'&$format=json"
    )
    return get_json(url)


@app.get("/cvm/funds/cadastro")
def cvm_fund_registry() -> list[dict[str, Any]]:
    url = "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi.csv"
    return get_csv(url)


@app.get("/cvm/funds/information")
def cvm_fund_information() -> list[dict[str, Any]]:
    url = "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_2024.zip"
    raise HTTPException(
        status_code=501,
        detail=(
            "Historical daily fund information is published as year/month ZIP datasets. "
            "Use the CVM open-data catalogue to select the required year/month; this endpoint "
            "is intentionally not downloading an entire multi-gigabyte archive."
        ),
    )


@app.get("/cvm/company/{dataset}")
def cvm_company_dataset(dataset: str, year: int = Query(..., ge=2000, le=2100)) -> Any:
    allowed = {"DFP", "ITR"}
    if dataset.upper() not in allowed:
        raise HTTPException(status_code=400, detail="dataset must be DFP or ITR")
    # CVM publishes structured annual company datasets in ZIP archives. Expose a
    # deterministic catalogue URL instead of attempting an unbounded archive fetch.
    return {
        "dataset": dataset.upper(),
        "year": year,
        "catalog_url": f"https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/{dataset.upper()}/DADOS/",
        "note": "Select the relevant annual ZIP and statement type from the official CVM catalogue.",
    }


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
def anbima_proxy(resource_path: str, **query: str) -> Any:
    base = os.getenv("ANBIMA_API_BASE_URL", "").rstrip("/")
    token = os.getenv("ANBIMA_API_TOKEN", "")
    if not base:
        raise HTTPException(status_code=503, detail="Set ANBIMA_API_BASE_URL for an entitled ANBIMA API")
    if resource_path.startswith("/") or ".." in resource_path or "://" in resource_path:
        raise HTTPException(status_code=400, detail="Invalid ANBIMA resource path")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = SESSION.get(f"{base}/{resource_path}", params=query, headers=headers, timeout=TIMEOUT)
        response.raise_for_status()
        return JSONResponse(content=response.json())
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"ANBIMA upstream request failed: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="ANBIMA endpoint did not return JSON") from exc
