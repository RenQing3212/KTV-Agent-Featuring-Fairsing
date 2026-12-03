"""Agent 层测试：离线规则 Agent 的工作循环、CPS 优先级调度、服务入口。

这里不调用真实大模型，所以不需要 API Key 也能跑；
LLM 路径通过 mock 思路验证"失败时会自动兜底到离线模式"。
"""

from __future__ import annotations

from agent.cps import (
    PRIORITY_EMERGENCY,
    PRIORITY_NORMAL,
    PRIORITY_SCHEDULE,
    CPSScheduler,
    classify_priority,
    make_requests,
)
from agent.ktv_agent import KTVAgentService
from agent.offline_agent import OfflineAgent
from tools.queue_manager import get_queue

ROOM = 1


# ---------------------------------------------------------------- 离线 Agent


def test_offline_agent_is_multistep(db):
    """一次请求里应该出现多次工具调用，而不是问一句答一句。"""
    agent = OfflineAgent(ROOM, "张三")
    result = agent.run("推荐三首适合朋友聚会的中文歌曲，帮我加入点歌列表")

    tool_names = [call["name"] for step in result["steps"] for call in step["tool_calls"]]
    assert "recommend_songs" in tool_names
    assert "add_songs_to_queue" in tool_names
    assert len(tool_names) >= 2
    assert get_queue(ROOM)["count"] == 3


def test_offline_agent_search(db):
    agent = OfflineAgent(ROOM, "张三")
    result = agent.run("帮我找三首周杰伦比较经典的歌曲")
    assert "周杰伦" in result["answer"]
    assert result["steps"][0]["tool_calls"][0]["name"] == "search_songs"


def test_offline_agent_add_song(db):
    agent = OfflineAgent(ROOM, "李四")
    result = agent.run("把《晴天》加入点歌队列")
    assert "晴天" in result["answer"]
    queue = get_queue(ROOM)
    assert queue["count"] == 1
    assert queue["items"][0]["user_name"] == "李四"


def test_offline_agent_schedule(db):
    from database.init_data import seed_demo_scenario

    seed_demo_scenario(ROOM)
    agent = OfflineAgent(ROOM, "张三")
    result = agent.run("帮我们四个人安排公平的演唱顺序")
    assert "赵六" in result["answer"]
    assert result["steps"][0]["tool_calls"][0]["name"] == "schedule_next_singer"


def test_offline_agent_no_crash_on_unknown(db):
    agent = OfflineAgent(ROOM, "张三")
    result = agent.run("今天天气怎么样")
    assert result["answer"]
    assert result["steps"][-1]["final"] is True


# ---------------------------------------------------------------- CPS


def test_classify_priority(db):
    assert classify_priority("赶紧切歌") == PRIORITY_EMERGENCY
    assert classify_priority("安排一下公平顺序") == PRIORITY_SCHEDULE
    assert classify_priority("帮我找几首歌") == PRIORITY_NORMAL


def test_cps_dispatch_order_by_priority(db):
    requests = make_requests(
        [
            ("张三", "帮我找周杰伦的歌"),
            ("李四", "切歌，紧急"),
            ("王五", "安排下一位"),
        ]
    )
    scheduler = CPSScheduler(concurrency=1)

    async def handler(request):
        return {"answer": f"{request.user_name} 处理完成"}

    output = scheduler.run_sync(requests, handler)
    assert output["dispatch_order"] == ["R02", "R03", "R01"]
    assert len(output["results"]) == 3
    assert [r["request_id"] for r in output["results"]] == ["R01", "R02", "R03"]


def test_cps_isolates_failures(db):
    requests = make_requests([("张三", "帮我找歌"), ("李四", "切歌")])
    scheduler = CPSScheduler(concurrency=1)

    async def handler(request):
        if request.user_name == "张三":
            raise RuntimeError("模拟单个请求崩溃")
        return {"answer": "ok"}

    output = scheduler.run_sync(requests, handler)
    by_id = {r["request_id"]: r for r in output["results"]}
    assert "error" in by_id["R01"]
    assert by_id["R02"]["answer"] == "ok"


# ---------------------------------------------------------------- 服务入口


def test_service_uses_offline_mode_without_key(db, monkeypatch):
    monkeypatch.delenv("KTV_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    service = KTVAgentService(room_id=ROOM, current_user="张三")
    assert service.mode == "offline"

    result = service.chat("把《稻香》加入队列")
    assert result.mode == "offline"
    assert "稻香" in result.answer
    assert get_queue(ROOM)["count"] == 1
