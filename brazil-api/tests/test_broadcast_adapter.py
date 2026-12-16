import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import broadcast_adapter as b


class BroadcastRoutes(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(b.router)
        self.client = TestClient(app)
        self.route = "/broadcast/equity/price/historical"
        self.params = {"symbol": "petr4", "start_date": "2025-12-01", "end_date": "2025-12-02"}
        self.env = {
            "BROADCAST_APPLICATION_ID": "app",
            "BROADCAST_LOGIN": "fixture-login",
            "BROADCAST_PASSWORD": "fixture-password",
        }
        self.session = {"token": "old", "refreshToken": "refresh", "sessionId": "sess"}
        self.vendor_data = {"success": True, "symbol": {"code": "PETR4"}, "data": [
            {"unixTime": 1764644400000, "open": 31.0, "high": 34.0, "low": 30.0,
             "close": 32.0, "quantity": 345, "volume": 99999},
            {"unixTime": 1764558000000, "open": 30.0, "high": 33.0, "low": 29.0,
             "close": 31.0, "quantity": 123, "volume": 88888},
        ]}

    def test_not_configured_and_invalid_query(self):
        with patch.dict("os.environ", {}, clear=True), patch.object(b, "_request") as req:
            self.assertEqual(self.client.get(self.route, params=self.params).status_code, 503)
            self.assertEqual(self.client.get(self.route, params=self.params | {"symbol": "../"}).status_code, 422)
            self.assertEqual(self.client.get(self.route, params=self.params | {"end_date": "2025-11-30"}).status_code, 422)
            self.assertEqual(self.client.get("/broadcast/status").json(), {"configured": False, "provider": "broadcast"})
            req.assert_not_called()

    def test_documented_native_contract(self):
        with patch.dict("os.environ", self.env, clear=True), patch.object(
            b, "_request", side_effect=[self.session, self.vendor_data, {"ok": True}]
        ) as req:
            response = self.client.get(self.route, params=self.params)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["provider"], "broadcast")
        self.assertEqual([x["date"] for x in body["results"]], ["2025-12-01", "2025-12-02"])
        self.assertEqual(body["results"][0], {"symbol": "PETR4", "date": "2025-12-01",
                         "open": 30.0, "high": 33.0, "low": 29.0, "close": 31.0, "volume": 123.0})
        self.assertEqual(req.call_args_list[0].args, (
            "POST", "/authentication/v1/login",
            {"applicationId": "app", "login": "fixture-login", "password": "fixture-password"}))
        self.assertEqual(req.call_args_list[1].args, (
            "POST", "/stock/v1/historical/symbol",
            {"symbol": "PETR4", "begin": 1764558000000, "end": 1764730799999, "resolution": "D"}, "old"))
        self.assertEqual(req.call_args_list[-1].kwargs, {"token": "old", "session_id": "sess"})

    def test_refresh_once_then_logout(self):
        with patch.dict("os.environ", self.env, clear=True), patch.object(b, "_request", side_effect=[
            self.session, b.UpstreamError(401), {"token": "new", "refreshToken": "new_refresh"},
            self.vendor_data, {"ok": True}
        ]) as req:
            self.assertEqual(self.client.get(self.route, params=self.params).status_code, 200)
        self.assertEqual(req.call_args_list[2].args, ("POST", "/authentication/v1/refresh",
                         {"token": "old", "refreshToken": "refresh"}))
        self.assertEqual(req.call_args_list[3].args[-1], "new")
        self.assertEqual(req.call_args_list[4].kwargs["token"], "new")

    def test_second_401_is_not_retried_and_payload_is_not_leaked(self):
        with patch.dict("os.environ", self.env, clear=True), patch.object(b, "_request", side_effect=[
            self.session, b.UpstreamError(401), {"token": "new", "refreshToken": "new_refresh"},
            b.UpstreamError(401), {"ok": True}
        ]) as req:
            response = self.client.get(self.route, params=self.params)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("fixture", response.text)
        self.assertEqual(req.call_count, 5)

    def test_invalid_vendor_response_still_logs_out(self):
        wrong_symbol = self.vendor_data | {"symbol": {"code": "VALE3"}}
        with patch.dict("os.environ", self.env, clear=True), patch.object(
            b, "_request", side_effect=[self.session, wrong_symbol, {"ok": True}]
        ) as req:
            self.assertEqual(self.client.get(self.route, params=self.params).status_code, 502)
        self.assertEqual(req.call_args.args, ("GET", "/authentication/v1/logout"))


if __name__ == "__main__":
    unittest.main()

