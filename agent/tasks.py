"""Task Manager 业务层 (Phase 3)。

职责:
  1. 权限校验: room_code / user_id 由后端上下文绑定, 不允许 LLM 伪造
  2. request_id 请求级幂等: 同一次请求重试不重复建任务
  3. 生命周期限制: Phase 3 只允许 pending → cancelled,
     不允许 Agent 直接改 running / completed / failed
  4. 多房间/多用户隔离: 所有查询都带 room_code 过滤

不做的事:
  - 不自动执行任务 (那是 Phase 5 Autonomous Executor)
  - 不实现 Event Listener (Phase 4)
  - 不暴露 task_start / task_complete / task_fail 给 Agent
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime

import ktv_local_store as store


# Phase 3 允许的状态迁移白名单
_ALLOWED_TRANSITIONS = {
    # 当前状态 → 允许迁到的状态集合
    "pending": {"cancelled"},
    "running": set(),       # Phase 3 不允许 Agent 操作
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
}


def _gen_task_id() -> str:
    """生成可读的 task_id: task_YYYYMMDD_<6位hex>"""
    date_str = datetime.now().strftime("%Y%m%d")
    return f"task_{date_str}_{uuid.uuid4().hex[:6]}"


def _gen_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:12]}"


def create_task(
    room_code: str,
    user_id: str,
    user_name: str,
    title: str,
    description: str,
    task_type: str,
    payload: dict | None = None,
    request_id: str | None = None,
) -> dict:
    """创建任务。

    Args:
        room_code: 后端绑定的房间号 (不可伪造)
        user_id:   后端绑定的用户 ID (不可伪造)
        user_name: 用户昵称
        title:     任务标题 (必填)
        description: 任务目标的自然语言描述
        task_type: 6 类枚举之一
        payload:   任务参数 (JSON 序列化存储)
        request_id: 请求级幂等键。同 request_id 重复创建返回已存在任务。
                    没传则自动生成 (每次调用都是新任务)。

    Returns:
        {ok, task, idempotent_hit, message}
    """
    # 参数校验
    if not room_code or not user_id:
        return {"ok": False, "message": "房间和用户上下文缺失"}
    if not title or not title.strip():
        return {"ok": False, "message": "任务标题不能为空"}
    if task_type not in store.TASK_TYPES:
        return {"ok": False, "message": f"task_type 必须是 {sorted(store.TASK_TYPES)} 之一"}

    # 检查房间是否存在 (至少要有成员)
    members = store.get_room_members(room_code)
    if not members:
        return {"ok": False, "message": f"房间 {room_code} 不存在"}

    # 检查用户是否在房间
    user_in_room = any(str(m.get("user_id") or "") == user_id for m in members)
    if not user_in_room:
        return {"ok": False, "message": f"用户 {user_name} 不在房间 {room_code} 内"}

    task_id = _gen_task_id()
    if not request_id:
        request_id = _gen_request_id()

    payload_json = json.dumps(payload, ensure_ascii=False) if payload else None

    result = store.task_create_row(
        task_id=task_id,
        room_code=room_code,
        user_id=user_id,
        user_name=user_name,
        title=title.strip(),
        description=description or "",
        task_type=task_type,
        request_id=request_id,
        payload_json=payload_json,
    )

    if not result.get("ok"):
        return {"ok": False, "message": result.get("message", "创建失败")}

    task = result["task"]
    if result.get("idempotent_hit"):
        return {
            "ok": True,
            "task": task,
            "idempotent_hit": True,
            "message": f"检测到重复请求，返回已存在的任务 {task['task_id']}",
        }
    return {
        "ok": True,
        "task": task,
        "idempotent_hit": False,
        "message": f"任务 {task['task_id']} 已创建 (pending)",
    }


def list_tasks(
    room_code: str,
    user_id: str | None = None,
    status: str | None = None,
) -> dict:
    """查询任务列表。始终按 room_code 过滤 (多房间隔离)。

    Args:
        room_code: 后端绑定的房间号
        user_id:   可选，只看某个用户的任务 (后端绑定)
        status:    可选，按状态过滤
    """
    if not room_code:
        return {"ok": False, "message": "房间上下文缺失"}

    if status and status not in store.TASK_STATUSES:
        return {"ok": False, "message": f"status 必须是 {sorted(store.TASK_STATUSES)} 之一"}

    tasks = store.task_list_rows(room_code, user_id=user_id, status=status)
    return {
        "ok": True,
        "count": len(tasks),
        "tasks": tasks,
    }


def get_task(task_id: str, room_code: str) -> dict:
    """查询单个任务。必须带 room_code 校验 (跨房间隔离)。"""
    if not task_id:
        return {"ok": False, "message": "task_id 不能为空"}
    task = store.task_get_row(task_id)
    if not task:
        return {"ok": False, "message": f"任务 {task_id} 不存在"}
    if str(task.get("room_code") or "") != str(room_code):
        # 不泄露其他房间任务的存在性
        return {"ok": False, "message": f"任务 {task_id} 不存在"}
    return {"ok": True, "task": task}


def cancel_task(task_id: str, room_code: str, user_id: str) -> dict:
    """取消任务。只允许 pending → cancelled。

    权限校验:
      - 任务必须在当前 room_code 下 (跨房间隔离)
      - 只能取消自己创建的任务 (user_id 匹配)
    """
    if not task_id:
        return {"ok": False, "message": "task_id 不能为空"}

    task = store.task_get_row(task_id)
    if not task:
        return {"ok": False, "message": f"任务 {task_id} 不存在"}

    # 跨房间隔离
    if str(task.get("room_code") or "") != str(room_code):
        return {"ok": False, "message": f"任务 {task_id} 不存在"}

    # 只能取消自己创建的任务
    if str(task.get("user_id") or "") != str(user_id):
        return {"ok": False,
                "message": f"只能取消自己创建的任务 (该任务由 {task.get('user_name')} 创建)"}

    # 状态迁移白名单
    current_status = task.get("status") or "pending"
    allowed = _ALLOWED_TRANSITIONS.get(current_status, set())
    if "cancelled" not in allowed:
        return {"ok": False,
                "message": f"任务当前状态为 {current_status}，不允许取消"}

    result = store.task_update_status(
        task_id=task_id,
        status="cancelled",
        progress_note="用户取消",
    )
    if not result.get("ok"):
        return {"ok": False, "message": result.get("message", "取消失败")}
    return {"ok": True, "task": result["task"],
            "message": f"任务 {task_id} 已取消"}
