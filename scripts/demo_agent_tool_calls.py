"""Agent 工具调用能力演示。

用于课堂/答辩展示，证明：
1. Agent 真的会调用工具（不是嘴上说"好的"）——每一步都有 tool_calls 和 observations
2. Agent 能做多步任务（搜 -> 点 -> 查 -> 再点），这是普通 AI 搜索引擎做不到的
3. FairSing 公平轮麦是 Agent 独有的决策能力（基于实时状态排序，不是查出来的）

运行：
    .venv\\Scripts\\python.exe scripts/demo_agent_tool_calls.py

可选参数：
    --mode offline    只用规则 Agent（不花钱，离线也能跑）
    --mode llm        强制用 LLM Agent（需要 .env 有 API Key）
    --mode auto       默认：有 Key 用 LLM，没 Key 用离线
    --scene 1/2/3     选一个场景（默认全跑）
"""

from __future__ import annotations

import argparse
import json
import os
import sys

# 让 Windows PowerShell 也支持 ANSI 颜色
if os.name == "nt":
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass

# 让 scripts/ 下的脚本能直接 import agent/、tools/、database/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.ktv_agent import KTVAgentService, extract_steps, get_llm_config, llm_available  # noqa: E402

# ---------------------------------------------------------------------------
# 演示场景
# ---------------------------------------------------------------------------

SCENES = [
    {
        "id": 1,
        "title": "场景 1: 多步任务 - 推荐三首聚会中文歌并加入队列",
        "desc": (
            "Agent 最基础的能力: 一个自然语言指令触发多步工具调用。\n"
            "普通 AI 搜索引擎只能返回歌单文本, 没法真的点歌。"
        ),
        "input": "推荐三首适合朋友聚会的中文歌, 并把它们加入我的点歌队列",
        "current_user": "张三",
    },
    {
        "id": 2,
        "title": "场景 2: 状态感知 - 帮我看看谁唱得最少, 安排下一位",
        "desc": (
            "这是 AI 搜索引擎做不到的 - 它不知道谁唱了几首、等了多久这种实时业务状态。\n"
            "Agent 先调 get_singing_stats 拿到全员数据, 再调 schedule_next_singer 按 FairSing 排序。"
        ),
        "input": "帮我查看大家的演唱情况, 然后按公平规则安排下一位演唱者",
        "current_user": "张三",
    },
    {
        "id": 3,
        "title": "场景 3: 复杂链 - 把周杰伦的歌找出来点上, 再安排公平顺序",
        "desc": (
            "完整的 Agent 工作循环: 搜歌 -> 点歌 -> 查队列 -> 统计 -> FairSing 排序 -> 回答。\n"
            "每一步都依赖上一步的结果, 这是 Agent 区别于单次 API 调用的核心。"
        ),
        "input": "帮我搜周杰伦的歌, 选三首加入我的队列, 然后看看当前大家的公平演唱顺序",
        "current_user": "张三",
    },
]


# ---------------------------------------------------------------------------
# 打印工具
# ---------------------------------------------------------------------------

try:
    BOLD = "\033[1m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    RESET = "\033[0m"
    DIM = "\033[2m"
except Exception:
    BOLD = CYAN = GREEN = YELLOW = RED = RESET = DIM = ""


def section(title: str) -> None:
    line = "=" * 70
    print(f"\n{BOLD}{CYAN}{line}")
    print(f"  {title}")
    print(f"{line}{RESET}")


def subtitle(text: str) -> None:
    print(f"\n{BOLD}{GREEN}>> {text}{RESET}")


def info(text: str) -> None:
    print(f"  {DIM}{text}{RESET}")


def user_input(text: str) -> None:
    print(f"\n{BOLD}{YELLOW}[USER] {text}{RESET}")


def print_step(step: dict) -> None:
    num = step.get("step", "?")
    tool_calls = step.get("tool_calls", [])
    obs = step.get("observations", "")
    final = step.get("final", False)
    error = step.get("error")

    if final and not tool_calls:
        print(f"\n  {BOLD}{GREEN}Step {num}  (final answer){RESET}")
        return

    for call in tool_calls:
        name = call.get("name", "?")
        args = call.get("arguments", {})
        print(f"\n  {BOLD}Step {num}{RESET}  ->  {BOLD}{CYAN}tool.{name}(){RESET}")
        if args:
            print(f"    {DIM}arguments: {json.dumps(args, ensure_ascii=False)}{RESET}")

    if error:
        print(f"    {RED}ERROR: {error}{RESET}")
        return

    # observations 可能很长, 截断显示
    obs_display = str(obs or "").replace("\n", " ")
    if len(obs_display) > 180:
        obs_display = obs_display[:180] + "...(truncated)"
    print(f"    observations: {DIM}{obs_display}{RESET}")


def print_result(result) -> None:
    print(f"\n{BOLD}{GREEN}[AGENT ANSWER]{RESET}")
    print(f"  {result.answer}")

    # 展示完整的 steps
    steps = result.steps
    if steps:
        print(f"\n{BOLD}-- 工作循环 (共 {len(steps)} 步) --{RESET}")
        for s in steps:
            print_step(s)
    else:
        info("(离线规则 Agent 不会记录 steps - 它是关键词匹配->动作的简单链路)")


def print_llm_steps(agent) -> None:
    """额外打印 LLM Agent memory 里的完整 ActionStep 细节。"""
    steps = extract_steps(agent)
    if not steps:
        return
    print(f"\n{BOLD}{DIM}-- smolagents memory 原始 steps (extract_steps 提取) --{RESET}")
    for s in steps:
        call_names = [c["name"] for c in s["tool_calls"]]
        print(f"  Step {s['step']}: {call_names}  final={s['final']}")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run_scene(scene: dict, force_mode: str = "auto", use_sub_agents: bool = False) -> None:
    section(scene["title"])
    info(scene["desc"])

    # 决定模式
    if force_mode == "auto":
        has_key = llm_available()
        mode = "llm" if has_key else "offline"
    elif force_mode == "llm":
        if not llm_available():
            print(f"{RED}[X] LLM 模式需要 API Key, 请在 .env 设置 KTV_API_KEY{RESET}")
            return
        mode = "llm"
    else:
        mode = "offline"

    mode_detail = "(真实 smolagents ToolCallingAgent 多步循环)" if mode == "llm" else "(关键词规则兜底, 业务工具同一套)"
    info(f"当前模式: {mode}  {mode_detail}")

    service = KTVAgentService(
        room_id=1,
        current_user=scene["current_user"],
        prefer_llm=(mode == "llm"),
        max_steps=8,
        use_sub_agents=use_sub_agents,
        cloud_mode=False,
    )

    if service.init_error:
        info(f"  [!] {service.init_error}")

    user_input(scene["input"])
    result = service.chat(scene["input"])
    print_result(result)

    # 如果是 LLM 模式, 额外展示 smolagents memory
    if result.mode == "llm" and service._agent is not None:
        print_llm_steps(service._agent)


def main() -> None:
    parser = argparse.ArgumentParser(description="KTV Agent 工具调用能力演示")
    parser.add_argument("--mode", choices=["auto", "llm", "offline"], default="auto",
                        help="auto=有 Key 用 LLM, 否则离线; llm=强制; offline=强制离线")
    parser.add_argument("--scene", choices=["1", "2", "3"], default=None,
                        help="只跑某个场景, 默认全跑")
    parser.add_argument("--sub-agents", action="store_true",
                        help="启用四个子 Agent (加分项演示)")
    args = parser.parse_args()

    # 环境预检
    section("环境检查")
    cfg = get_llm_config()
    info(f"  KTV_API_KEY 已设置: {'是' if cfg['api_key'] else '否'}")
    info(f"  KTV_API_BASE: {cfg['api_base']}")
    info(f"  KTV_MODEL_ID: {cfg['model_id']}")
    info(f"  SQLite 数据库: data/ktv.db")

    # 决定跑哪些场景
    scenes = SCENES
    if args.scene:
        scenes = [s for s in SCENES if str(s["id"]) == args.scene]

    for scene in scenes:
        run_scene(scene, force_mode=args.mode, use_sub_agents=args.sub_agents)

    # 总结
    section("三个核心问题的回答")
    print(f"""
  {BOLD}1. Agent 真的在调用工具吗?{RESET}
     -> 看上面的"工作循环"输出: 每一步都有 Step N -> tool.xxx() 和 observations。
       这些是 smolagents ToolCallingAgent 自动记录的 ActionStep, 不是伪造的。
       extract_steps() 从 agent.memory.steps 里拿出来的原始数据。

  {BOLD}2. 和 AI 搜索引擎的区别?{RESET}
     -> 场景 2 和 3 最能体现: AI 搜索引擎不知道"张三唱了 5 首、等了 2 分钟"
       这种实时业务状态, 更不会按 FairSing 规则做公平排序。
       Agent 能: 先查 -> 再算 -> 再决策。这是"有状态的多步工作循环"。

  {BOLD}3. 关于四个子 Agent?{RESET}
     -> 是加分项 (smolagents managed_agents 层级调度), 但默认关闭。
       单 Agent + 全量 15 个工具已经能完成所有场景, 更稳定、token 消耗更少。
       四个子 Agent 的真正价值是"权限隔离" - 比如 song_finder 只能查不能改,
       在安全敏感场景有用, 但 KTV 单 Agent 足够。
""")


if __name__ == "__main__":
    main()
