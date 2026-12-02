import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.main import create_app


@pytest.fixture
def client(broker, repo, clock):
    app = create_app(AppConfig(autostart_engine=False, log_level="WARNING"), connector=broker, repo=repo, clock=clock)
    with TestClient(app) as c:
        yield c


def test_status_and_health(client):
    assert client.get("/api/health").json()["connected"] is True
    snap = client.get("/api/status").json()
    assert snap["status"] == "STOPPED" and snap["account_mode"] == "DEMO"
    assert snap["account"]["balance"] == 10_000


def test_controls(client):
    assert client.post("/api/bot/start").json()["status"] == "RUNNING"
    assert client.post("/api/bot/pause").json()["status"] == "PAUSED"
    assert client.post("/api/bot/stop").json()["status"] == "STOPPED"
    assert client.post("/api/bot/close-all").json()["remaining"] == 0
    assert client.post("/api/bot/mode", json={"mode": "SEMI_AUTO"}).json()["operating_mode"] == "SEMI_AUTO"
    assert client.post("/api/bot/risk/reset").status_code == 200


def test_live_mode_blocked_by_default(client):
    r = client.post("/api/bot/account-mode", json={"mode": "LIVE", "confirmation": "ENABLE LIVE TRADING"})
    assert r.status_code == 409
    req = client.get("/api/bot/live-requirements").json()
    assert req["server_allows_live"] is False


def test_settings_roundtrip_and_validation(client):
    s = client.get("/api/settings").json()["settings"]
    s["exits"]["quick_profit_min_net"] = 0.35
    s["trading"]["symbols"] = [" EURUSD ", "GBPUSD", "gbpusd"]
    out = client.put("/api/settings", json=s).json()["settings"]
    assert out["exits"]["quick_profit_min_net"] == 0.35 and out["trading"]["symbols"] == ["EURUSD", "GBPUSD"]
    s["exits"]["sl_value"] = 0      # SL is mandatory
    assert client.put("/api/settings", json=s).status_code == 422
    s["exits"]["sl_value"] = 1
    s["trading"]["timeframe"] = "H4"
    assert client.put("/api/settings", json=s).status_code == 422
    assert len(client.get("/api/strategies").json()) == 9


def test_market_endpoints(client):
    c = client.get("/api/market/EURUSD/candles?timeframe=M5&count=100").json()
    assert len(c["candles"]["close"]) == 100 and "ema_fast" in c["candles"]
    assert "EURUSD" in client.get("/api/market/analysis").json()
    assert client.get("/api/symbols").json()["specs"]["EURUSD"]["digits"] == 5


def test_history_endpoints(client):
    assert client.get("/api/trades").json()["total"] == 0
    assert isinstance(client.get("/api/logs").json(), list)
    assert "all_time" in client.get("/api/stats").json()
    assert isinstance(client.get("/api/equity").json(), list)


def test_backtest_endpoint(client):
    r = client.post("/api/backtest", json={"symbol": "EURUSD", "bars": 600}).json()
    run_id = r["runs"][0]["id"]
    detail = client.get(f"/api/backtests/{run_id}").json()
    assert "metrics" in detail and "equity_curve" in detail
    assert client.get("/api/bot/live-requirements").json()["backtests_run"] == 1


def test_websocket_snapshot(client):
    with client.websocket_connect("/ws") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snapshot" and msg["data"]["broker"] == "sim"
        ws.send_text("ping")


def test_case_sensitive_symbol_candles(repo, clock):
    from dataclasses import replace
    from app.connectors.simulated import DEFAULT_SYMBOLS, SimulatedBroker
    b = SimulatedBroker(symbols={"XAUUSDm": replace(DEFAULT_SYMBOLS["XAUUSD"], name="XAUUSDm")}, seed=3, clock=clock,
                        history_minutes=300)
    b.connect()
    app = create_app(AppConfig(autostart_engine=False, log_level="WARNING"), connector=b, repo=repo, clock=clock)
    with TestClient(app) as c:
        assert c.get("/api/market/XAUUSDm/candles?count=60").status_code == 200


def test_presets_endpoints(client):
    names = [p["name"] for p in client.get("/api/settings/presets").json()]
    assert names == ["prudent", "equilibre", "actif"]
    r = client.post("/api/settings/preset", json={"name": "actif"}).json()
    assert r["settings"]["strategy"]["min_confirmations"] == 1
    assert client.post("/api/settings/preset", json={"name": "nope"}).status_code == 409
    assert isinstance(client.get("/api/diagnostics").json(), dict)
