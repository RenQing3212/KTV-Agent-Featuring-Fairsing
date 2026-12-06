"""API 配置管理：多通道优先级读取。

优先级（从高到低）：
1. Streamlit session_state（界面上实时修改）
2. st.secrets（Streamlit Community Cloud 的 secrets.toml）
3. 环境变量 / 本地 .env 文件
4. 默认值

这样本地开发用 .env，云端部署用 secrets.toml，代码不用改。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


@dataclass
class APIConfig:
    api_key: str = ""
    api_base: str = ""
    model_id: str = "deepseek-chat"

    def has_key(self) -> bool:
        return bool(self.api_key.strip())


def _read_dotenv_only() -> dict[str, str]:
    """只读 .env 文件本身（不走 os.environ）。"""
    if not ENV_PATH.exists():
        return {}
    data: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        data[key.strip()] = val.strip().strip('"').strip("'")
    return data


def _try_st_secrets() -> dict[str, str]:
    """尝试从 Streamlit secrets 读取（云部署时可用）。"""
    try:
        import streamlit as st
        s = st.secrets
        if hasattr(s, "get"):
            return {
                "KTV_API_KEY": (s.get("KTV_API_KEY", "") or "").strip(),
                "KTV_API_BASE": (s.get("KTV_API_BASE", "") or "").strip(),
                "KTV_MODEL_ID": (s.get("KTV_MODEL_ID", "deepseek-chat") or "deepseek-chat").strip(),
            }
    except Exception:
        pass
    return {}


def load_from_env() -> APIConfig:
    """统一入口：st.secrets → os.environ → .env 文件 → 默认值。"""
    # 1. 先查 st.secrets
    secrets_data = _try_st_secrets()
    api_key = secrets_data.get("KTV_API_KEY", "")
    api_base = secrets_data.get("KTV_API_BASE", "")
    model_id = secrets_data.get("KTV_MODEL_ID", "")

    # 2. 再查 os.environ（兼容 DeepSeek/OpenAI 的通用变量名）
    api_key = api_key or (os.getenv("KTV_API_KEY") or "").strip()
    api_key = api_key or (os.getenv("DEEPSEEK_API_KEY") or "").strip()
    api_key = api_key or (os.getenv("OPENAI_API_KEY") or "").strip()
    api_base = api_base or (os.getenv("KTV_API_BASE") or "").strip()
    if not api_base and os.getenv("DEEPSEEK_API_KEY"):
        api_base = os.getenv("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1")
    if not api_base and os.getenv("OPENAI_API_KEY"):
        api_base = os.getenv("OPENAI_API_BASE", "https://api.openai.com/v1")
    model_id = model_id or (os.getenv("KTV_MODEL_ID") or "").strip()
    if not model_id and os.getenv("DEEPSEEK_API_KEY"):
        model_id = "deepseek-chat"

    # 3. 最后查 .env 文件
    if not api_key or not api_base:
        dotenv_data = _read_dotenv_only()
        api_key = api_key or dotenv_data.get("KTV_API_KEY", "").strip()
        api_base = api_base or dotenv_data.get("KTV_API_BASE", "").strip()
        model_id = model_id or dotenv_data.get("KTV_MODEL_ID", "").strip()

    return APIConfig(
        api_key=api_key,
        api_base=api_base,
        model_id=model_id or "deepseek-chat",
    )


def read_dotenv() -> APIConfig:
    """兼容旧接口：直接读 .env 文件（不经过 secrets）。"""
    data = _read_dotenv_only()
    return APIConfig(
        api_key=data.get("KTV_API_KEY", ""),
        api_base=data.get("KTV_API_BASE", ""),
        model_id=data.get("KTV_MODEL_ID", "deepseek-chat"),
    )


def write_dotenv(cfg: APIConfig) -> None:
    """本地保存到 .env（不影响云端 secrets）。"""
    lines = [
        "# K歌助手 · API 配置",
        "# 留空 KTV_API_KEY 则自动使用离线规则 Agent",
        "# DeepSeek 示例：KTV_API_BASE=https://api.deepseek.com/v1  KTV_MODEL_ID=deepseek-chat",
        "",
        f"KTV_API_KEY={cfg.api_key.strip()}",
        f"KTV_API_BASE={cfg.api_base.strip()}",
        f"KTV_MODEL_ID={cfg.model_id.strip() or 'deepseek-chat'}",
        "",
    ]
    ENV_PATH.write_text("\n".join(lines), encoding="utf-8")
