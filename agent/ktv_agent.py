"""Agent 装配与运行入口。

分两条路径：
- llm 模式：smolagents 的 ToolCallingAgent 负责工作循环与工具调度；
- offline 模式：agent/offline_agent.py 的规则 Agent 兜底。

两条路径共用同一套 tools/ 业务函数，所以行为差异只体现在"谁来做决策"。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from agent.api_config import APIConfig, load_from_env, read_dotenv, write_dotenv
from agent.offline_agent import OfflineAgent
from agent.prompt import build_instructions, build_task_prompt
from database.models import list_users


@dataclass
class ChatResult:
    answer: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    mode: str = "offline"
    error: str = ""
    # 云端模式下的操作意图，由前端执行并写入云端队列
    intents: list[dict[str, Any]] = field(default_factory=list)


def get_llm_config() -> dict[str, str | None]:
    """读取 API 配置。优先级：环境变量 → .env → 默认值。

    注意：已移除 st.secrets / st.session_state 优先逻辑，
    因为 Streamlit 入口（app.py）已废弃——现在生产部署用 Flask + gunicorn，
    配置来源统一用 Render 环境变量或本地 .env。
    """
    cfg = load_from_env()
    return {
        "api_key": cfg.api_key.strip() or None,
        "api_base": cfg.api_base.strip() or None,
        "model_id": cfg.model_id.strip() or "deepseek-chat",
    }


def llm_available() -> bool:
    return bool(get_llm_config()["api_key"])


def save_llm_config(api_key: str, api_base: str, model_id: str, persist: bool = True) -> APIConfig:
    """更新配置并（可选）写入 .env 文件。"""
    import os

    import streamlit as st

    cfg = APIConfig(
        api_key=api_key.strip(),
        api_base=api_base.strip(),
        model_id=model_id.strip() or "gpt-4o-mini",
    )
    st.session_state["_api_key"] = cfg.api_key
    st.session_state["_api_base"] = cfg.api_base
    st.session_state["_api_model"] = cfg.model_id
    if persist:
        write_dotenv(cfg)
    os.environ["KTV_API_KEY"] = cfg.api_key
    os.environ["KTV_API_BASE"] = cfg.api_base
    os.environ["KTV_MODEL_ID"] = cfg.model_id
    return cfg


def build_agent(
    room_id: int = 1,
    current_user: str = "张三",
    max_steps: int = 10,
    use_sub_agents: bool = False,   # 保留参数向后兼容, 但不再走子 Agent 分支
    cloud_mode: bool = False,
    cloud_toolset: dict | None = None,  # 保留参数向后兼容, 不再使用
):
    """构造 smolagents 的 ToolCallingAgent。

    2026-12-25 Phase 2: 统一单 Agent 架构。
    - 14 个工具覆盖搜索/推荐/队列/房间/FairSing/播放
    - 云端模式 (cloud_mode=True): 工具直接操作 ktv_local_store 真实 DB,
      不再依赖前端传 queue 快照, 也不再 emit intent。
    - use_sub_agents / cloud_toolset 参数保留是为了向后兼容旧调用方,
      但 build_specialist_agents 已删除, 永远走单 Agent 分支。
    """
    from smolagents import OpenAIServerModel, ToolCallingAgent

    cfg = get_llm_config()
    if not cfg["api_key"]:
        raise RuntimeError("未配置 KTV_API_KEY / OPENAI_API_KEY")

    model = OpenAIServerModel(
        model_id=cfg["model_id"],
        api_base=cfg["api_base"],
        api_key=cfg["api_key"],
    )

    # 构造指令 (统一 room_code / user_name)
    room_code = str(room_id)
    if cloud_mode:
        users = []  # Agent 工具自己读 DB
    else:
        users = [u["name"] for u in list_users(room_id, only_active=True)]
    instructions = build_instructions(room_code, current_user, users, cloud_mode=cloud_mode)

    # 单 Agent 模式: 统一工具集, 真实 DB 执行闭环
    if cloud_mode:
        from agent.cloud_tools import build_agent_tools
        # Phase 3: 把 current_user (昵称) 解析成后端绑定的 user_id
        # 不让 LLM 自己传 user_id 或 room_code
        resolved_user_id = _resolve_user_id_from_store(room_code, current_user)
        tools = build_agent_tools(
            room_code=room_code,
            user_id=resolved_user_id,
            user_name=current_user,
        )
    else:
        from agent.tool_registry import ALL_TOOLS
        tools = ALL_TOOLS

    return ToolCallingAgent(
        tools=tools, model=model, instructions=instructions,
        max_steps=max_steps, verbosity_level=0,
    )


def _resolve_user_id_from_store(room_code: str, user_name: str) -> str:
    """把昵称解析成 ktv_room_members.user_id。找不到则回退用 user_name 本身。"""
    try:
        import ktv_local_store as store
        members = store.get_room_members(room_code)
        for m in members:
            if (m.get("display_name") or "") == user_name:
                return str(m.get("user_id") or "")
            if str(m.get("user_id") or "") == user_name:
                return user_name
    except Exception:
        pass
    return user_name


def extract_steps(agent) -> list[dict[str, Any]]:
    """把 smolagents 的 memory 转成前端能渲染的步骤列表。

    这是"Agent 可观测性"的关键：用户/老师能看到每一步调了什么工具、拿到了什么。
    """
    steps: list[dict[str, Any]] = []
    memory = getattr(agent, "memory", None)
    for raw in getattr(memory, "steps", []) or []:
        if type(raw).__name__ != "ActionStep":
            continue
        calls = []
        for call in getattr(raw, "tool_calls", None) or []:
            calls.append(
                {
                    "name": getattr(call, "name", "unknown"),
                    "arguments": getattr(call, "arguments", None),
                }
            )
        observations = getattr(raw, "observations", "") or ""
        steps.append(
            {
                "step": getattr(raw, "step_number", len(steps) + 1),
                "tool_calls": calls,
                "observations": str(observations)[:600],
                "final": bool(getattr(raw, "is_final_answer", False)),
                "error": getattr(raw, "error", None),
            }
        )
    return steps


class KTVAgentService:
    """对上层（Streamlit）暴露的统一接口。"""

    def __init__(
        self,
        room_id: int = 1,
        current_user: str = "张三",
        prefer_llm: bool = True,
        max_steps: int = 8,
        use_sub_agents: bool | None = None,
        cloud_mode: bool = False,
    ):
        self.room_id = room_id
        self.current_user = current_user
        self.prefer_llm = prefer_llm
        self.max_steps = max_steps
        self.cloud_mode = cloud_mode
        if use_sub_agents is None:
            use_sub_agents = os.getenv("KTV_SUB_AGENTS", "").strip().lower() in ("1", "true", "yes")
        self.use_sub_agents = use_sub_agents
        self.mode = "offline"
        self.init_error = ""
        self._agent = None
        # 云端模式不用本地 SQLite 的离线 Agent：没有云端快照时它只会写错数据源
        self._offline = None if cloud_mode else OfflineAgent(room_id, current_user)
        self._try_init_llm()

    # ------------------------------------------------------------ 内部

    def _try_init_llm(self) -> None:
        if not (self.prefer_llm and llm_available()):
            return
        try:
            self._agent = build_agent(
                self.room_id, self.current_user, self.max_steps, self.use_sub_agents, self.cloud_mode
            )
            self.mode = "llm"
        except Exception as exc:  # 环境问题不应该让应用起不来
            self._agent = None
            self.mode = "offline"
            self.init_error = f"LLM 初始化失败，已切换离线模式：{exc}"

    # ------------------------------------------------------------ 对外

    def chat(self, text: str, cloud_toolset: dict | None = None) -> ChatResult:
        """处理一个用户请求。

        cloud_mode=True 时直接操作 ktv_local_store 真实 DB (新架构, 无 intent)。
        每次请求构建新 Agent 实例, 彻底避免多用户/多请求串话。
        """
        try:
            # 每次请求新建 Agent, 状态完全隔离
            agent = build_agent(
                self.room_id, self.current_user, self.max_steps,
                self.use_sub_agents, self.cloud_mode,
            )
            answer = agent.run(build_task_prompt(text))
            return ChatResult(
                answer=str(answer),
                steps=extract_steps(agent),
                mode="llm",
            )
        except Exception as exc:
            if self.cloud_mode:
                # 云端模式无离线兜底
                return ChatResult(
                    answer=f"AI 暂时无法处理: {exc}",
                    mode="error",
                    error=f"LLM 调用失败: {exc}",
                )
            # 本地模式降级到离线规则 Agent
            if self._offline is not None:
                result = self._offline.run(text)
                return ChatResult(
                    answer=result["answer"],
                    steps=result["steps"],
                    mode="offline",
                    error=f"LLM 调用失败, 已用离线规则兜底: {exc}",
                )
            return ChatResult(
                answer=f"AI 暂时无法处理: {exc}",
                mode="error",
                error=f"LLM 调用失败: {exc}",
            )

    def reset(self) -> None:
        """清空对话记忆，但保留数据库里的业务状态。"""
        self._agent = None
        self._offline = None if self.cloud_mode else OfflineAgent(self.room_id, self.current_user)
        self._try_init_llm()

    def update_context(self, room_id: int, current_user: str) -> None:
        """切换房间或点歌人时重建 Agent（提示词里带了房间上下文）。"""
        self.room_id = room_id
        self.current_user = current_user
        self.reset()


def run_agent_once(text: str, room_id: int = 1, user: str = "张三") -> ChatResult:
    """命令行/测试用的快捷入口。"""
    return KTVAgentService(room_id=room_id, current_user=user).chat(text)
