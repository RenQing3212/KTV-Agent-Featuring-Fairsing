"""驱动工厂：按环境变量选择并缓存当前设备驱动。

配置项（.env / 环境变量 / Streamlit Secrets 注入）：
    CPS_DRIVER          simulator（默认） | http
    CPS_HTTP_BASE_URL   中控地址，默认 http://127.0.0.1:8765
    CPS_HTTP_TOKEN      可选 Bearer 令牌
    CPS_HTTP_TIMEOUT    单次请求超时秒数，默认 3
    CPS_HTTP_RETRIES    失败重试次数，默认 2
    CPS_HTTP_FALLBACK   读失败是否降级到仿真，默认 true
"""

from __future__ import annotations

import os

try:  # python-dotenv 是项目依赖；本地 .env 生效
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

from cps.drivers.http_driver import HttpDeviceDriver
from cps.drivers.simulator_driver import SimulatorDriver

_active: SimulatorDriver | HttpDeviceDriver | None = None


def _env_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _build_from_env() -> SimulatorDriver | HttpDeviceDriver:
    kind = os.getenv("CPS_DRIVER", "simulator").strip().lower()
    if kind == "http":
        return HttpDeviceDriver(
            base_url=os.getenv("CPS_HTTP_BASE_URL", "http://127.0.0.1:8765"),
            token=os.getenv("CPS_HTTP_TOKEN", ""),
            timeout=float(os.getenv("CPS_HTTP_TIMEOUT", "3")),
            retries=int(os.getenv("CPS_HTTP_RETRIES", "2")),
            fallback=_env_bool("CPS_HTTP_FALLBACK", True),
        )
    return SimulatorDriver()


def get_active_driver() -> SimulatorDriver | HttpDeviceDriver:
    """返回当前驱动（单例）。首次调用时按环境变量构建。"""
    global _active
    if _active is None:
        _active = _build_from_env()
    return _active


def set_active_driver(driver: SimulatorDriver | HttpDeviceDriver) -> None:
    """强制指定驱动（测试用）。"""
    global _active
    _active = driver


def reset_active_driver() -> None:
    """清空缓存，下次 get 时重新读环境变量构建。用于配置变更后热重载。"""
    global _active
    _active = None
