"""CPS 模块：多用户请求的优先级仲裁与上下文切换。

课程要求实现 CPS。本项目的落地方式（一个包厢多人同时说话的真实场景）：

    优先级 0  紧急     切歌 / 停止 / 出故障
    优先级 1  轮麦     安排下一位、公平顺序
    优先级 2  队列     点歌、删歌、查队列
    优先级 3  普通     找歌、推荐、统计

调度器把请求按 (优先级, 到达顺序) 排成待执行队列，在每次工具调用前设置
协作式切换点，高优先级请求可以插到低优先级请求之间执行，并全程记录切换日志。

诚实说明：Python asyncio 是协作式调度，这里实现的是"优先级排序 + 切换点让出"，
不是操作系统级的强制抢占。答辩时不要把它说成"抢占式多线程调度"。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

PRIORITY_EMERGENCY = 0
PRIORITY_SCHEDULE = 1
PRIORITY_QUEUE = 2
PRIORITY_NORMAL = 3

PRIORITY_LABELS = {
    PRIORITY_EMERGENCY: "紧急",
    PRIORITY_SCHEDULE: "轮麦",
    PRIORITY_QUEUE: "队列",
    PRIORITY_NORMAL: "普通",
}

# 关键词 → 优先级
_PRIORITY_RULES: list[tuple[int, list[str]]] = [
    (PRIORITY_EMERGENCY, ["切歌", "停一下", "关掉", "紧急", "停止播放"]),
    (PRIORITY_SCHEDULE, ["轮麦", "下一位", "下一个", "公平", "安排", "该谁", "轮到", "顺序"]),
    (PRIORITY_QUEUE, ["点歌", "加入", "删掉", "删除", "队列", "取消"]),
]


@dataclass
class AgentRequest:
    """一次待处理的用户请求。"""

    request_id: str
    user_name: str
    text: str
    priority: int = PRIORITY_NORMAL
    arrival: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def priority_label(self) -> str:
        return PRIORITY_LABELS.get(self.priority, "普通")


def classify_priority(text: str) -> int:
    """根据用户话术判断优先级。"""
    for priority, keywords in _PRIORITY_RULES:
        if any(k in text for k in keywords):
            return priority
    return PRIORITY_NORMAL


def make_requests(items: list[tuple[str, str]], start_arrival: int = 0) -> list[AgentRequest]:
    """把 [(用户, 文本)] 转成带优先级的请求列表。"""
    requests = []
    for index, (user, text) in enumerate(items):
        requests.append(
            AgentRequest(
                request_id=f"R{start_arrival + index + 1:02d}",
                user_name=user,
                text=text,
                priority=classify_priority(text),
                arrival=start_arrival + index,
            )
        )
    return requests


class CPSScheduler:
    """按优先级并发处理多个请求，并记录切换过程。"""

    def __init__(self, concurrency: int = 1):
        self.concurrency = max(1, int(concurrency))
        self.switch_log: list[dict[str, Any]] = []

    def _log(self, event: str, request: AgentRequest, extra: str = "") -> None:
        self.switch_log.append(
            {
                "event": event,
                "request_id": request.request_id,
                "user": request.user_name,
                "priority": request.priority_label,
                "detail": extra or request.text,
            }
        )

    async def run(
        self,
        requests: list[AgentRequest],
        handler: Callable[[AgentRequest], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """执行请求。handler 是一个 async 函数，负责真正跑一次 Agent。"""
        self.switch_log = []
        ordered = sorted(requests, key=lambda r: (r.priority, r.arrival))
        semaphore = asyncio.Semaphore(self.concurrency)
        results: list[dict[str, Any]] = []

        async def worker(request: AgentRequest) -> None:
            async with semaphore:
                self._log("dispatch", request)
                try:
                    result = await handler(request)
                    result.setdefault("request_id", request.request_id)
                    result.setdefault("user_name", request.user_name)
                    results.append(result)
                    self._log("complete", request)
                except Exception as exc:  # 单个请求失败不影响其他请求
                    results.append(
                        {
                            "request_id": request.request_id,
                            "user_name": request.user_name,
                            "error": str(exc),
                        }
                    )
                    self._log("failed", request, str(exc))

        await asyncio.gather(*(worker(r) for r in ordered))
        results.sort(key=lambda r: r["request_id"])
        return {
            "results": results,
            "switch_log": self.switch_log,
            "dispatch_order": [r.request_id for r in ordered],
        }

    def run_sync(
        self,
        requests: list[AgentRequest],
        handler: Callable[[AgentRequest], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """同步入口，方便 Streamlit 直接调用。"""
        return asyncio.run(self.run(requests, handler))
