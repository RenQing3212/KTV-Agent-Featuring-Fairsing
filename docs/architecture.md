# 系统架构

## 分层

```
┌──────────────────────────────────────────────────────┐
│ Streamlit 前端  app.py                                │
│ 聊天 / 队列 / 公平轮麦面板 / CPS 演示 / 演唱记录         │
└───────────────────────┬──────────────────────────────┘
                        │ chat(text) -> ChatResult
┌───────────────────────▼──────────────────────────────┐
│ Agent 层  agent/                                      │
│  ktv_agent.py  装配 Agent、提取执行步骤、LLM/离线切换    │
│  prompt.py     系统提示词（含房间号、点歌人、成员列表）    │
│  cps.py        优先级仲裁与上下文切换                    │
│  tool_registry.py  业务函数 → smolagents Tool 适配      │
│  offline_agent.py  关键词规则 Agent（兜底 + 对照实现）    │
├──────────────────────────────────────────────────────┤
│ 业务工具层  tools/  纯 Python，不依赖框架                 │
│  song_search / song_recommend / queue_manager /        │
│  fair_scheduler                                        │
├──────────────────────────────────────────────────────┤
│ 数据层  database/ + SQLite                             │
│  rooms / songs / users / queue / singing_records /     │
│  schedule_state                                        │
└──────────────────────────────────────────────────────┘
```

## 一次请求的完整链路

以"推荐三首适合朋友聚会的中文歌并加入点歌列表"为例：

1. `app.py` 收到输入 → `KTVAgentService.chat(text)`
2. `build_task_prompt()` 包装成任务描述 → `ToolCallingAgent.run()`
3. 模型决定调用 `recommend_songs(scene="聚会", language="中文", limit=3, room_id=1)`
4. `tool_registry.recommend_songs` → `tools.song_recommend.recommend_songs`
   → `database.models.all_songs` / `list_queue`（排除已点过的歌）
5. 工具返回 JSON 字符串 → 作为 Observation 进入 memory
6. 模型看到结果，继续调用 `add_songs_to_queue(...)`，重复 4-5
7. 模型调用 `final_answer` 结束循环
8. `extract_steps(agent)` 从 `agent.memory.steps` 提取每一步 →
   前端用 expander 展示"第 N 步调用了什么工具、拿到什么结果"

关键点：**第 3-7 步是循环，不是一次调用**。这正是"工作循环"和"聊天机器人"的区别。

## 数据表

| 表 | 作用 | 关键字段 |
|---|---|---|
| `songs` | 曲库（65 首元数据） | title / artist / language / genre / difficulty / tags |
| `users` | 房间成员 | room_id / name / status(active/left) / joined_at |
| `queue` | 点歌队列 | song_id / user_id / status(pending/singing/done) |
| `singing_records` | 演唱历史 | user_id / song_id / round_no / sung_at |
| `schedule_state` | 调度状态 | round_no / last_singer_id / scheduled_user_id |

`schedule_state.scheduled_user_id` 是 FairSing 的"防重复安排"标记，
在 `mark_song_sung` 里被 `clear_scheduled_user` 清除。

## 为什么工具层不依赖框架

`tools/` 里所有函数都是普通 Python 函数，入参出参都是 dict/list。
好处：

1. `tests/test_tools.py`、`tests/test_scheduler.py` 可以完全不碰大模型就跑；
2. 如果 smolagents 不可用，把 `tool_registry.py` 的 9 个函数直接注册进
   `offline_agent.py` 的规则循环即可，业务代码一行不改；
3. 答辩时"业务逻辑在哪"这个问题有唯一答案：`tools/`。
