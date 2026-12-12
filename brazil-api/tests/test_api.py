import io
import os
import sys
import zipfile
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import main


@pytest.fixture
def client():
    return TestClient(main.app)


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_ibge_indicator_uses_validated_path_and_query(monkeypatch, client):
    calls = []
    monkeypatch.setattr(main, "get_json", lambda url, params=None: calls.append((url, params)) or [{"id": 1}])
    response = client.get("/ibge/indicadores/5938?periodos=202401&localidades=N1%5Ball%5D")
    assert response.status_code == 200
    assert calls[0][0].endswith("/5938/periodos/202401/variaveis")
    assert calls[0][1]["localidades"] == "N1[all]"


def test_ibge_rejects_invalid_periods(client):
    response = client.get("/ibge/indicadores/5938?periodos=../../admin")
    assert response.status_code == 400


def test_ibge_series_validates_numeric_ids(monkeypatch, client):
    monkeypatch.setattr(main, "get_json", lambda *args, **kwargs: [])
    assert client.get("/ibge/series/5938/37").status_code == 200
    assert client.get("/ibge/series/nope/37").status_code == 400


def test_ibge_aggregates_filters_case_insensitively(monkeypatch, client):
    monkeypatch.setattr(main, "get_json", lambda *args, **kwargs: [
        {"nome": "IPCA"}, {"nome": "PIB"}, {"nome": "IPCA mensal"}
    ])
    response = client.get("/ibge/agregados?search=ipca&limit=10")
    assert [row["nome"] for row in response.json()] == ["IPCA", "IPCA mensal"]


def test_bacen_sgs_validates_dates_and_builds_query(monkeypatch, client):
    calls = []
    monkeypatch.setattr(main, "get_json", lambda url, params=None: calls.append((url, params)) or [])
    response = client.get("/bacen/sgs/433?start=01%2F01%2F2024&end=31%2F01%2F2024")
    assert response.status_code == 200
    assert ".sgs.433/" in calls[0][0]
    assert calls[0][1]["formato"] == "json"
    assert client.get("/bacen/sgs/433?start=99%2F99%2F2024&end=31%2F01%2F2024").status_code == 400


def test_ptax_uses_encoded_odata_parameters(monkeypatch, client):
    calls = []
    monkeypatch.setattr(main, "get_json", lambda url, params=None: calls.append((url, params)) or {"value": []})
    response = client.get("/bacen/ptax?currency=USD&date=12-11-2026")
    assert response.status_code == 200
    assert "CotacaoMoedaDia" in calls[0][0]
    assert calls[0][1]["@moeda"] == "'USD'"
    assert "$format" in calls[0][1]
    assert client.get("/bacen/ptax?currency=USD%27%26x%3D1&date=12-11-2026").status_code == 422


def test_cvm_registry_reads_public_csv(monkeypatch, client):
    monkeypatch.setattr(main, "get_csv", lambda url: [{"CNPJ_FUNDO": "123"}])
    response = client.get("/cvm/funds/cadastro")
    assert response.status_code == 200
    assert response.json()[0]["CNPJ_FUNDO"] == "123"


def test_cvm_monthly_dataset_rejects_invalid_month(client):
    assert client.get("/cvm/funds/information/2026/13").status_code == 400


def test_cvm_company_rejects_unsupported_statement(client):
    assert client.get("/cvm/company/DFP/2025/UNKNOWN").status_code == 400


def test_cvm_zip_dataset_is_parsed_with_limit(monkeypatch):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("inf_diario_fi_202612.csv", "CNPJ_FUNDO;VL_QUOTA\n123;1.25\n")
    response = Mock()
    response.content = payload.getvalue()
    response.raise_for_status = Mock()
    monkeypatch.setattr(main.SESSION, "get", Mock(return_value=response))
    result = main.get_zip_csv("https://example.test/dataset.zip", "inf_diario_fi_", 10)
    assert str(result[0]["CNPJ_FUNDO"]) == "123"
    assert result[0]["VL_QUOTA"] == 1.25


def test_anbima_requires_entitled_endpoint(monkeypatch, client):
    monkeypatch.delenv("ANBIMA_API_BASE_URL", raising=False)
    response = client.get("/anbima/market-data")
    assert response.status_code == 503


def test_anbima_proxy_forwards_token_and_query(monkeypatch, client):
    monkeypatch.setenv("ANBIMA_API_BASE_URL", "https://api.anbima.example/v1")
    monkeypatch.setenv("ANBIMA_API_TOKEN", "test-token")
    mocked = Mock()
    mocked.json.return_value = {"data": []}
    mocked.raise_for_status = Mock()
    monkeypatch.setattr(main.SESSION, "get", Mock(return_value=mocked))
    response = client.get("/anbima/market-data?date=2026-12-11")
    assert response.status_code == 200
    args, kwargs = main.SESSION.get.call_args
    assert args[0] == "https://api.anbima.example/v1/market-data"
    assert kwargs["headers"]["Authorization"] == "Bearer test-token"
    assert kwargs["params"]["date"] == "2026-12-11"


def test_anbima_rejects_traversal(client, monkeypatch):
    monkeypatch.setenv("ANBIMA_API_BASE_URL", "https://api.anbima.example")
    response = client.get("/anbima/%2e%2e/admin")
    assert response.status_code in (400, 404)
