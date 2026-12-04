"""CPS 设备驱动层测试。

覆盖：
1. SimulatorDriver 冒烟（默认驱动行为零变化）
2. HttpDeviceDriver 单测（打桩 requests.request）：
   - 请求构造 / 重试 / 错误分型 / 读降级 / 写不降级
3. driver_factory 按 CPS_DRIVER 选驱动
4. 端到端：真实起 mock_cps_server 线程，HTTP 驱动发真请求
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import mock_cps_server  # noqa: E402

from cps import driver_factory  # noqa: E402
from cps.drivers.http_driver import HttpDeviceDriver  # noqa: E402
from cps.drivers.simulator_driver import SimulatorDriver  # noqa: E402


# ---------------------------------------------------------------- 夹具

@pytest.fixture(autouse=True)
def _reset_driver(tmp_path, monkeypatch):
    """每个用例：把数据库指向临时文件（防止仿真降级污染项目真实库），
    并重置全局驱动单例，避免 CPS_DRIVER 选择互相污染。"""
    monkeypatch.setenv("KTV_DB_PATH", str(tmp_path / "cps_test.db"))
    driver_factory.reset_active_driver()
    yield
    driver_factory.reset_active_driver()


class _FakeResp:
    def __init__(self, status: int, payload=None, json_exc: bool = False) -> None:
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self._json_exc = json_exc

    def json(self):
        if self._json_exc:
            raise ValueError("not json")
        return self._payload


# ================================================================= 1. 仿真驱动

def test_simulator_smoke(db):
    drv = SimulatorDriver()
    drv.init_room_devices(1)
    devices = drv.read_all(1)
    assert {d["device_id"] for d in devices} == {
        "mic_1", "speaker_1", "display_1", "controller_1"
    }

    # 麦克风默认 idle → 不在唱
    snap = drv.perceive_room(1)
    assert snap["is_singing"] is False

    res = drv.send_command(1, "mic_1", "mic_use")
    assert res["ok"] is True
    assert res["before"] == "idle"
    assert res["after"] == "in_use"

    # 感知反映真实状态
    assert drv.perceive_room(1)["is_singing"] is True

    # 幂等：重复下发同状态不写新事件
    before_events = len(drv.list_events(1))
    again = drv.send_command(1, "mic_1", "mic_use")
    assert again["ok"] is True
    assert len(drv.list_events(1)) == before_events

    # 未知指令被拒
    bad = drv.send_command(1, "mic_1", "nope")
    assert bad["ok"] is False


# ================================================================= 2. HTTP 驱动单测

def test_http_request_construction():
    drv = HttpDeviceDriver(
        base_url="http://ctrl.example/", token="tok123", timeout=3, retries=0
    )
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(200, {"ok": True, "devices": []}),
    ) as m, mock.patch("cps.drivers.http_driver.time.sleep"):
        drv.read_all(1)

    m.assert_called_once()
    args, kwargs = m.call_args
    assert args == ("GET", "http://ctrl.example/devices")
    assert kwargs["params"] == {"room_id": 1}
    assert kwargs["timeout"] == 3
    assert kwargs["headers"]["Authorization"] == "Bearer tok123"
    assert kwargs["headers"]["Content-Type"] == "application/json"


def test_http_no_token_no_auth_header():
    drv = HttpDeviceDriver(base_url="http://x", token="", retries=0)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(200, {"ok": True, "devices": []}),
    ) as m, mock.patch("cps.drivers.http_driver.time.sleep"):
        drv.read_all(1)
    _, kwargs = m.call_args
    assert "Authorization" not in kwargs["headers"]


def test_http_command_post_body():
    drv = HttpDeviceDriver(base_url="http://x", retries=0)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(200, {"ok": True, "before": "idle", "after": "in_use"}),
    ) as m, mock.patch("cps.drivers.http_driver.time.sleep"):
        res = drv.send_command(1, "mic_1", "mic_use")
    assert res["ok"] is True
    assert res["after"] == "in_use"
    args, kwargs = m.call_args
    assert args == ("POST", "http://x/command")
    assert kwargs["json"] == {"room_id": 1, "device_id": "mic_1", "command": "mic_use"}


def test_http_unknown_command_not_sent():
    """未知指令在驱动层本地拒绝，不发 HTTP 请求。"""
    drv = HttpDeviceDriver(base_url="http://x", retries=0)
    with mock.patch("cps.drivers.http_driver.requests.request") as m:
        res = drv.send_command(1, "mic_1", "nope")
    assert res["ok"] is False
    m.assert_not_called()


def test_http_retry_on_connection_error_then_success():
    drv = HttpDeviceDriver(base_url="http://x", retries=2)
    import requests as _req

    effects = [
        _req.exceptions.ConnectionError("boom"),
        _req.exceptions.ConnectionError("boom"),
        _FakeResp(200, {"ok": True, "devices": []}),
    ]
    with mock.patch(
        "cps.drivers.http_driver.requests.request", side_effect=effects
    ) as m, mock.patch("cps.drivers.http_driver.time.sleep"):
        res = drv.read_all(1)
    assert res == []
    assert m.call_count == 3  # retries + 1


def test_http_error_classification_auth_401():
    drv = HttpDeviceDriver(base_url="http://x", retries=2, fallback=False)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(401, {"message": "bad token"}),
    ) as m, mock.patch("cps.drivers.http_driver.time.sleep"):
        res = drv.read_all(1)
    # 401 不重试，立刻返回
    assert m.call_count == 1
    assert drv.last_error["error_type"] == "auth"
    assert res == []  # 无降级返回空


def test_http_error_classification_server_500():
    drv = HttpDeviceDriver(base_url="http://x", retries=0)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(500),
    ), mock.patch("cps.drivers.http_driver.time.sleep"):
        drv.send_command(1, "mic_1", "mic_use")
    assert drv.last_error["error_type"] == "server"


def test_http_error_classification_network_and_timeout():
    import requests as _req

    # network
    drv = HttpDeviceDriver(base_url="http://x", retries=0, fallback=False)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        side_effect=_req.exceptions.ConnectionError("nope"),
    ), mock.patch("cps.drivers.http_driver.time.sleep"):
        drv.read_all(1)
    assert drv.last_error["error_type"] == "network"

    # timeout
    drv2 = HttpDeviceDriver(base_url="http://x", retries=0, fallback=False)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        side_effect=_req.exceptions.Timeout("slow"),
    ), mock.patch("cps.drivers.http_driver.time.sleep"):
        drv2.read_all(1)
    assert drv2.last_error["error_type"] == "timeout"


def test_http_read_fallback_to_simulator():
    drv = HttpDeviceDriver(base_url="http://x", retries=0, fallback=True)
    # 给一个假的仿真兜底，避免依赖数据库
    fake_sim = mock.Mock()
    fake_sim.read_all.return_value = [{"device_id": "sim_mic"}]
    drv._simulator = fake_sim

    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(500),
    ), mock.patch("cps.drivers.http_driver.time.sleep"):
        res = drv.read_all(1)
    assert res == [{"device_id": "sim_mic"}]
    fake_sim.read_all.assert_called_once_with(1)


def test_http_read_no_fallback_returns_empty():
    drv = HttpDeviceDriver(base_url="http://x", retries=0, fallback=False)
    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(500),
    ), mock.patch("cps.drivers.http_driver.time.sleep"):
        res = drv.read_all(1)
    assert res == []


def test_http_write_failure_does_not_fallback():
    """写失败绝不降级到仿真——避免『假装控制了真实设备』。"""
    drv = HttpDeviceDriver(base_url="http://x", retries=0, fallback=True)
    fake_sim = mock.Mock()
    drv._simulator = fake_sim

    with mock.patch(
        "cps.drivers.http_driver.requests.request",
        return_value=_FakeResp(500),
    ), mock.patch("cps.drivers.http_driver.time.sleep"):
        res = drv.send_command(1, "mic_1", "mic_use")

    assert res["ok"] is False
    assert "未写入真实设备" in res["message"]
    fake_sim.send_command.assert_not_called()


# ================================================================= 3. 工厂

def test_factory_picks_http(monkeypatch):
    monkeypatch.setenv("CPS_DRIVER", "http")
    monkeypatch.setenv("CPS_HTTP_BASE_URL", "http://my-ctrl:9000")
    monkeypatch.setenv("CPS_HTTP_TOKEN", "abc")
    driver_factory.reset_active_driver()
    drv = driver_factory.get_active_driver()
    assert isinstance(drv, HttpDeviceDriver)
    assert drv.base_url == "http://my-ctrl:9000"
    assert drv.token == "abc"


def test_factory_picks_simulator(monkeypatch):
    monkeypatch.setenv("CPS_DRIVER", "simulator")
    driver_factory.reset_active_driver()
    assert isinstance(driver_factory.get_active_driver(), SimulatorDriver)


def test_factory_default_is_simulator(monkeypatch):
    monkeypatch.delenv("CPS_DRIVER", raising=False)
    driver_factory.reset_active_driver()
    assert isinstance(driver_factory.get_active_driver(), SimulatorDriver)


# ================================================================= 4. 端到端

@pytest.fixture()
def mock_server():
    """起一个真实 mock 中控线程，用完关闭。返回 (server, base_url)。"""
    server = mock_cps_server.make_server(0, "")  # port=0 → OS 分配
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield server, f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


def test_e2e_http_against_mock(mock_server):
    _, base = mock_server
    drv = HttpDeviceDriver(base_url=base, retries=1, fallback=False)

    # 健康检查
    hc = drv.health_check()
    assert hc["ok"] is True
    assert hc["driver"] == "http"

    # 读全部：4 台默认设备
    devices = drv.read_all(1)
    assert len(devices) == 4
    ids = {d["device_id"] for d in devices}
    assert ids == {"mic_1", "speaker_1", "display_1", "controller_1"}

    # 读单台
    mic = drv.read_device(1, "mic_1")
    assert mic is not None
    assert mic["device_type"] == "microphone"
    assert mic["state"] == "idle"

    # 写指令：before/after 正确，状态真的变了
    res = drv.send_command(1, "mic_1", "mic_use")
    assert res["ok"] is True
    assert res["before"] == "idle"
    assert res["after"] == "in_use"
    assert drv.read_device(1, "mic_1")["state"] == "in_use"

    # 事件流记录了这次下发
    events = drv.list_events(1, limit=5)
    assert any(e["command"] == "mic_use" for e in events)

    # 未知设备读返回空，不抛
    assert drv.read_device(1, "不存在") is None


def test_e2e_token_auth(mock_server_token):
    server, base, token = mock_server_token
    # 没带 token → 鉴权失败
    drv_no = HttpDeviceDriver(base_url=base, retries=0, fallback=False)
    hc = drv_no.health_check()
    assert hc["ok"] is False
    assert hc["error_type"] == "auth"

    # 带正确 token → 成功
    drv_ok = HttpDeviceDriver(base_url=base, token=token, retries=0)
    assert drv_ok.health_check()["ok"] is True
    assert len(drv_ok.read_all(1)) == 4


@pytest.fixture()
def mock_server_token():
    token = "s3cret"
    server = mock_cps_server.make_server(0, token)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield server, f"http://127.0.0.1:{port}", token
    server.shutdown()
    server.server_close()
