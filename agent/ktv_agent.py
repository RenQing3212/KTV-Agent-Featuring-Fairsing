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


def get_llm_config() -> dict[str, str | None]:
    """读取 API 配置。优先级：session_state → st.secrets → os.environ → .env → 默认值。"""
    try:
        import streamlit as st

        ss_key = (st.session_state.get("_api_key") or "").strip()
        if ss_key:
            return {
                "api_key": ss_key or None,
                "api_base": (st.session_state.get("_api_base") or "").strip() or None,
                "model_id": (st.session_state.get("_api_model") or "").strip() or "deepseek-chat",
            }
    except Exception:
        pass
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


def build_specialist_agents(model, room_id: int = 1) -> list:
    """构造三个专职子 Agent（加分项：层级调度）。

    每个子 Agent 只拿到自己职责范围内的工具，职责边界非常清晰：
    - song_finder        只负责找歌、推荐
    - queue_manager      只负责增删查队列
    - fair_scheduler     只负责统计、轮麦、标记唱完
    - playback_controller 只负责真实播放/切歌（自然语言"唱/播放/下一首"）

    主 Agent 通过 managed_agents 把子 Agent 当成"工具"来调用。
    """
    from smolagents import ToolCallingAgent

    from agent.tool_registry import (
        add_songs_to_queue,
        get_queue,
        get_singing_stats,
        mark_song_sung,
        play_song,
        recommend_songs,
        remove_song_from_queue,
        schedule_next_singer,
        search_songs,
    )

    common = {"model": model, "max_steps": 6, "verbosity_level": 0}

    finder = ToolCallingAgent(
        tools=[search_songs, recommend_songs],
        name="song_finder",
        description=(
            f"找歌专员。给它歌手、语种、风格、场景、数量等条件，它返回候选歌曲清单。"
            f"房间号固定为 {room_id}。它不会点歌。"
        ),
        **common,
    )
    queue_agent = ToolCallingAgent(
        tools=[add_songs_to_queue, remove_song_from_queue, get_queue],
        name="queue_manager",
        description=(
            f"点歌队列专员。负责把歌加入某个人的队列、删除队列里的歌、查看当前队列。"
            f"房间号固定为 {room_id}。它不负责推荐歌，也不负责判断该谁唱。"
        ),
        **common,
    )
    scheduler = ToolCallingAgent(
        tools=[get_singing_stats, schedule_next_singer, mark_song_sung],
        name="fair_scheduler",
        description=(
            f"轮麦专员。负责统计谁唱了几首、按 FairSing 规则安排下一位、把歌唱完记为一条记录。"
            f"房间号固定为 {room_id}。"
        ),
        **common,
    )
    playback = ToolCallingAgent(
        tools=[play_song],
        name="playback_controller",
        description=(
            f"播放控制专员。用户说'播放/放一首/唱 X'、'切歌'、'下一首'时交给它，"
            f"它调用 play_song 真实出声，并点亮显示屏和麦克风。房间号固定为 {room_id}。"
            f"它不负责找歌（那是 song_finder）也不负责队列增删（那是 queue_manager）。"
        ),
        **common,
    )
    return [finder, queue_agent, scheduler, playback]


def build_agent(
    room_id: int = 1,
    current_user: str = "张三",
    max_steps: int = 8,
    use_sub_agents: bool = False,
):
    """构造 smolagents 的 ToolCallingAgent。

    use_sub_agents=True 时启用"主 Agent + 三个专职子 Agent"的层级调度模式。
    默认关闭：单 Agent + 全量工具更省 token、链路更短，适合日常演示。
    """
    from smolagents import OpenAIServerModel, ToolCallingAgent

    from agent.tool_registry import ALL_TOOLS

    cfg = get_llm_config()
    if not cfg["api_key"]:
        raise RuntimeError("未配置 KTV_API_KEY / OPENAI_API_KEY")

    model = OpenAIServerModel(
        model_id=cfg["model_id"],
        api_base=cfg["api_base"],
        api_key=cfg["api_key"],
    )
    users = [u["name"] for u in list_users(room_id, only_active=True)]
    instructions = build_instructions(room_id, current_user, users)

    if use_sub_agents:
        managed = build_specialist_agents(model, room_id)
        instructions += (
            "\n# 子 Agent 使用说明\n"
            "你手下有四个专职子 Agent：song_finder（找歌）、queue_manager（点歌队列）、"
            "fair_scheduler（轮麦调度）、playback_controller（播放/切歌）。\n"
            "多步任务请按职责分派：先让 song_finder 找歌，再让 queue_manager 点歌，"
            "需要安排顺序时交给 fair_scheduler，用户要'播放/唱/下一首'时交给 playback_controller 真实出声。\n"
            "不要自己直接调用它们的内部工具。\n"
        )
        return ToolCallingAgent(
            tools=[],
            model=model,
            managed_agents=managed,
            instructions=instructions,
            max_steps=max_steps,
            verbosity_level=0,
        )

    return ToolCallingAgent(
        tools=ALL_TOOLS,
        model=model,
        instructions=instructions,
        max_steps=max_steps,
        verbosity_level=0,
    )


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
    ):
        self.room_id = room_id
        self.current_user = current_user
        self.prefer_llm = prefer_llm
        self.max_steps = max_steps
        if use_sub_agents is None:
            use_sub_agents = os.getenv("KTV_SUB_AGENTS", "").strip().lower() in ("1", "true", "yes")
        self.use_sub_agents = use_sub_agents
        self.mode = "offline"
        self.init_error = ""
        self._agent = None
        self._offline = OfflineAgent(room_id, current_user)
        self._try_init_llm()

    # ------------------------------------------------------------ 内部

    def _try_init_llm(self) -> None:
        if not (self.prefer_llm and llm_available()):
            return
        try:
            self._agent = build_agent(
                self.room_id, self.current_user, self.max_steps, self.use_sub_agents
            )
            self.mode = "llm"
        except Exception as exc:  # 环境问题不应该让应用起不来
            self._agent = None
            self.mode = "offline"
            self.init_error = f"LLM 初始化失败，已切换离线模式：{exc}"

    # ------------------------------------------------------------ 对外

    def chat(self, text: str) -> ChatResult:
        if self._agent is not None:
            try:
                answer = self._agent.run(build_task_prompt(text))
                return ChatResult(
                    answer=str(answer),
                    steps=extract_steps(self._agent),
                    mode="llm",
                )
            except Exception as exc:
                result = self._offline.run(text)
                return ChatResult(
                    answer=result["answer"],
                    steps=result["steps"],
                    mode="offline",
                    error=f"LLM 调用失败，已用离线规则兜底：{exc}",
                )

        result = self._offline.run(text)
        return ChatResult(
            answer=result["answer"],
            steps=result["steps"],
            mode="offline",
            error=self.init_error,
        )

    def reset(self) -> None:
        """清空对话记忆，但保留数据库里的业务状态。"""
        self._agent = None
        self._offline = OfflineAgent(self.room_id, self.current_user)
        self._try_init_llm()

    def update_context(self, room_id: int, current_user: str) -> None:
        """切换房间或点歌人时重建 Agent（提示词里带了房间上下文）。"""
        self.room_id = room_id
        self.current_user = current_user
        self.reset()


def run_agent_once(text: str, room_id: int = 1, user: str = "张三") -> ChatResult:
    """命令行/测试用的快捷入口。"""
    return KTVAgentService(room_id=room_id, current_user=user).chat(text)
