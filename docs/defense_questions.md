# 答辩问题准备

## 一、工作循环

**Q：你的 Agent 工作循环在哪一行？**

分两条路径：

- LLM 路径：循环由 smolagents 的 `MultiStepAgent._run_stream()` 驱动，
  循环体在 `_step_stream()` 里：拼上下文 → `model.generate()` → 解析 tool_calls
  → 执行工具 → 写回 `ActionStep.observations` → 判断是否调用 `final_answer` 终止。
- 离线路径（我写的）：`agent/offline_agent.py` 的 `run()` → `_detect_intent()`
  → 对应 `_handle_*()`，每次 `_call()` 记录一步 `{tool_calls, observations}`。
  例如"推荐并点歌"会连续产生两步工具调用，而不是一次回答。

**Q：怎么防止死循环？**

两层：框架层 `max_steps=8`，超了抛 `AgentMaxStepsError`；
业务层工具都返回 `ok` 字段，失败原因写在 `message` 里，模型能看到并换策略。

## 二、工具使用

**Q：工具怎么注册的？参数 schema 从哪来？**

`agent/tool_registry.py` 用 `@tool` 装饰器。它的实现是读函数签名的类型注解
和 docstring（必须有 `Args:` 段），反射生成 JSON Schema。
所以工具函数必须写类型注解，否则注册直接报 `TypeHintParsingException`。

**Q：为什么工具返回 JSON 字符串而不是 dict？**

模型看到的是文本，字符串最稳定；同时我在拼接时截断了长字段，
避免一次工具返回几千 token 把上下文撑爆。

**Q：工具报错会怎样？**

业务函数不抛异常，统一返回 `{"ok": False, "message": "..."}`。
框架层面工具抛错会被包成 `AgentToolExecutionError` 写进 `ActionStep.error`，
模型下一步能看到错误信息。两种情况 UI 都会显示出来。

## 三、CPS

**Q：你的 CPS 具体实现了什么？**

`agent/cps.py`：

1. `classify_priority()` 按话术分级：紧急（切歌）0 > 轮麦 1 > 队列 2 > 普通 3；
2. `CPSScheduler.run()` 按 `(优先级, 到达顺序)` 排序，用 `asyncio.Semaphore`
   控制并发度，每个请求执行前后写 `switch_log`；
3. 单个请求异常被隔离，不影响其他请求（`test_cps_isolates_failures`）。

**Q：这是抢占式调度吗？**

不是。Python asyncio 是协作式调度，我实现的是"优先级排序 + 切换点让出 + 切换日志"。
说成抢占式是错的，答辩时要明确这一点。真要抢占需要多进程或任务队列。

## 四、FairSing 公平轮麦（自定义功能）

**Q：为什么这个算自定义功能？**

普通点歌系统只往队列尾部追加，不决定"谁先唱"。
FairSing 引入演唱记录、等待时间、轮次状态三张数据，并据此生成一个全序，
还能回答"为什么是他"。核心代码 `tools/fair_scheduler.py`，约 250 行，全部自研。

**Q：排序键为什么这么设计？**

```python
(是否已被安排, 演唱总次数, 最近一次演唱时间, 本轮是否唱过, user_id)
```

- `是否已被安排` 放最前：防止同一个人被连续安排两次（工程规则）；
- 次数越少越优先：公平性的主指标；
- 时间越早越优先：等得久的先唱，避免有人一直轮不到；
- 本轮是否唱过：次数相同时避免"同一轮里同一个人唱两首"；
- `user_id` 兜底：保证全序稳定，相同输入永远相同输出，可以写断言。

**Q：边界情况怎么处理？**

| 情况 | 处理 |
|---|---|
| 成员离场 | `users.status='left'`，进 `skipped`，不参与排序 |
| 成员没点歌 | `pending_songs==0`，同样跳过（规则 4） |
| 全都没歌 | 返回 `ok=False`，提示"没有可安排的歌手" |
| 同一人被重复安排 | `schedule_state.scheduled_user_id` 标记，排序时压后 |
| 一轮结束 | `_maybe_advance_round()`：本轮有人唱过，且所有还有歌的人都唱过 → `round_no+1` |

**Q：等待时间怎么算？**

唱过的人用最后一次 `sung_at`；从没唱过的人用 `joined_at`（进房时间）。
所以"新来的人不会因为没记录就被当成等了 0 分钟"。

## 五、加分项：子 Agent

**Q：子 Agent 怎么实现的？**

`agent/ktv_agent.py` 的 `build_specialist_agents()` 构造 3 个子 Agent：
`song_finder`（只拿搜索/推荐工具）、`queue_manager`（只拿队列工具）、
`fair_scheduler`（只拿统计/轮麦工具）。
smolagents 的 `managed_agents` 参数会把它们包装成主 Agent 可调用的"工具"，
主 Agent 负责任务分派。默认关闭（`tools=[]` + `managed_agents=[...]`），
设置 `KTV_SUB_AGENTS=1` 启用。

**Q：为什么默认关闭？**

每个子 Agent 是独立的一轮多步循环，token 消耗和延迟都成倍增加。
单 Agent + 全量工具已经能完成同样的任务，演示更稳。

## 六、工程细节

**Q：没有 API Key 还能演示吗？**

能。`KTVAgentService` 检测不到 Key 时自动用 `OfflineAgent`，
它调用的是同一套 `tools/`，工作循环、CPS、FairSing 全部可用，
只是"理解意图"从 LLM 换成了关键词规则。LLM 调用失败也会自动降级。

**Q：为什么业务层不写 SQL？**

SQL 全在 `database/models.py`。这样换存储（比如换 PostgreSQL）只需要改一个文件，
而且 `tools/` 的测试不依赖具体 SQL。

**Q：测试怎么做的？**

32 个用例，`pytest tests -q` 全通过。每个用例用 `tmp_path` + `KTV_DB_PATH`
环境变量隔离数据库，互不干扰。调度算法的测试不碰大模型，所以跑得很快（2 秒内）。

**Q：你踩过最大的坑是什么？**

1. Python 3.15 + smolagents 的 dataclass 注解兼容问题 → 换 3.13；
2. `seed_demo_scenario` 在写事务里再开连接导致 `database is locked` → 改成单连接；
3. `ToolCallingAgent` 不接受纯文本结束，必须调 `final_answer` → 假模型冒烟测试发现；
4. 意图识别顺序错误导致"推荐并点歌"被识别成单纯点歌，还把歌名"朋友"误匹配出来 → 调整判断顺序 + 增加"先搜再点"的兜底分支。
