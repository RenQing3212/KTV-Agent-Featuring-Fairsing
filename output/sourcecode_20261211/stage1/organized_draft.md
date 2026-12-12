# KTV Agent 源码理解文档

## 写在前面：这份文档怎么用

这份文档的目的不是介绍功能，而是帮你真正读懂源码、应对老师的一对一深度提问。老师反复强调三点：对项目的理解程度、投入的时间精力、独立思考能力。核验时会逐行追问"工作循环在哪一行""工具怎么注册""为什么这么设计"。因此全文围绕一个原则组织：**每个结论都指到具体的文件和函数**，让你能当场翻源码给老师看。

项目经历了两个 stark 不同的阶段，读源码前必须分清，否则会答错版本：

- **阶段一（单机原型）**：Streamlit + SQLite + smolagents，代码在 `app.py`、`database/`、`tools/`。这一阶段把工作循环、工具、CPS 三条基础能力跑通并用 32 个测试固定。
- **阶段二（云端交付版，当前正式版）**：Render 单端口部署 + WorkBuddy 云服务，唯一前端是 `web/index.html`，唯一权威队列是云端 `ktv_room_queue`。`app.py` 降级为调试入口，不再交付。

老师问到某个功能时，先判断它属于哪一阶段，再定位源码。下面按"老师的理解要求"逐条展开。

## 一、技术选型：为什么选 smolagents

作业允许"基于开源 Agent 项目二次开发"，老师更推荐这条路，但明确提醒不要选太复杂、看不懂内部细节的项目。选 smolagents 1.26.0 的理由有三条，这些都是答辩可以直接讲的：

1. **框架轻量、能读透**。核心就是 `agents.py` / `tools.py` / `models.py` 三个文件，工具调用和多步循环的实现可以完整读懂，符合"不为用框架而用框架"。
2. **工作循环可见**。它把每一步动作存成 `ActionStep`，我们能把它摊开在界面上，让"工作循环"这件事被老师看见，而不是藏在黑盒里。
3. **模型可替换**。`OpenAIServerModel` 指向任意 OpenAI 兼容服务，换成 DeepSeek、通义、本地 vLLM 都不用改代码，只改环境变量。本项目用的是 DeepSeek 的 `deepseek-chat`。

一个真实的选型代价：本机 Python 3.15 与 smolagents 的 dataclass 注解不兼容（`memory.py` 的 `ActionStep` 注解在惰性求值时把字段名 `dict` 解析成了方法）。处理办法是用 Python 3.13 建独立 venv，并在 `requirements.txt` 里写明"不要用 3.15"。这是"投入精力"的一个具体证据。

## 二、必做功能①：工作循环

### 2.1 框架层面的循环在哪

老师问"你的 Agent 工作循环在哪一行"，标准答案分两层。

LLM 路径的循环由 smolagents 框架驱动，入口是 `MultiStepAgent.run()`，真正的循环体在 `_run_stream()` 和 `_step_stream()` 里。每一轮 `_step_stream` 做五件事：

1. `write_memory_to_messages()`：把历史步骤拼成对话上下文；
2. `model.generate(...)`：调用大模型，传入工具列表；
3. 解析 `chat_message.tool_calls`，校验参数，执行工具；
4. 把工具结果写回 `ActionStep.observations`；
5. 如果工具调用是 `final_answer`，终止循环。

这五步就是"工作循环"的全部。框架帮我们省掉的是第 1、2、3 步的胶水代码，约 200–300 行；第 4、5 步与业务逻辑无关。这段源码逐行读过，记录在 `docs/source_analysis.md` 第 1 节，答辩时可以翻开指给老师看。

**防死循环**是双层设计：框架层 `max_steps=8`，超过抛 `AgentMaxStepsError`；业务层工具都返回 `ok` 字段，失败原因写在 `message` 里，模型看得见就能换策略。

一个必须讲清的坑：`ToolCallingAgent` 不接受纯文本作为结束，模型必须调用 `final_answer` 工具才算终止。用假模型做冒烟测试时返回纯文本会得到 `The model output does not contain any JSON blob.` 并一路跑到 `max_steps`。确认框架行为后，冒烟脚本改为调用 `final_answer`，循环才正常终止。

### 2.2 我们自己写的循环：离线路径

`agent/offline_agent.py` 是关键词规则驱动的 Agent，没有 API Key 时自动启用。它的 `run()` → `_detect_intent()` → 对应 `_handle_*()`，每次 `_call()` 记录一步 `{tool_calls, observations}`。它调用的是**同一套 `tools/` 业务函数**，所以工作循环、CPS、FairSing 全部可用，差异只在"谁来做决策"——LLM 换成关键词规则。这让答辩演示不依赖网络和外围服务。

### 2.3 可观测性：让循环"看得见"

`agent/ktv_agent.py` 的 `extract_steps(agent)` 是"Agent 可观测性"的关键：它遍历 `agent.memory.steps`，只挑 `ActionStep`，把每一步的 `tool_calls`（工具名 + 参数）和 `observations`（截断到 600 字）转成前端能渲染的字典。前端默认把这段思考过程折叠，点击展开，老师能看到"第 N 步调用了什么工具、拿到了什么结果"。这是把抽象的"工作循环"变成现场证据的设计。

## 三、必做功能②：工具使用

### 3.1 @tool 装饰器做了什么

工具注册用 `@tool` 装饰器，位于 `agent/tool_registry.py`（本地模式）。它的实现本质是：**读函数签名的类型注解和 docstring（必须有 `Args:` 段），反射生成 JSON Schema**。所以工具函数必须写类型注解，否则注册时直接报 `TypeHintParsingException`。这段原理在 `docs/source_analysis.md` 第 2 节有逐行分析。

运行时验证结果：本项目 9 个工具全部注册成功，参数被自动解析。例如 `search_songs` 解析出 `['keyword', 'artist', 'language', 'genre', 'tag', 'difficulty_max', 'limit']`。

### 3.2 工具返回什么、为什么

工具返回 JSON 字符串而不是 dict，原因有两个：模型看到的是文本，字符串最稳定；长字段做截断，避免一次工具返回几千 token 撑爆上下文。业务函数统一返回 `{"ok": false, "message": "..."}`，不抛异常；框架层面工具抛错会被包成 `AgentToolExecutionError` 写进 `ActionStep.error`，模型下一步能看到，界面也会显示。

工具层（`tools/`）全部是普通 Python 函数，入参出参都是 dict/list，不依赖框架。好处是 `tests/test_tools.py`、`tests/test_scheduler.py` 可以完全不碰大模型就跑，换存储只改 `database/models.py` 一个文件。"业务逻辑在哪"有唯一答案：`tools/`。

### 3.3 云端模式的巧思：写操作变成"意图"

这是项目最关键的一处架构创新，也是从单机版演进到交付版的核心。

在云端模式下（`agent/cloud_tools.py`），工具分三类：

- **只读曲库**：`cloud_search_songs` / `cloud_recommend_songs`，曲库是静态参考数据，权威源是 `data/songs.json`；
- **读队列快照**：`cloud_get_queue`，读的是前端 `/chat` 请求带来的云端队列快照，不是本地 SQLite；
- **写意图**：`cloud_add_songs` / `cloud_remove_song` / `cloud_pin_song` / `cloud_play_song` / `cloud_next_song` / `cloud_finish_song` / `cloud_schedule_next`，只 emit 意图，不直接写库。

`_CtxTool._emit()` 的实现是往 `ctx["intents"]` 里 append 一条 `{"op": op, **kw}`，然后返回 `ok:true` 并附一段 note，明确告诉模型"这只是意图，前端稍后执行，此刻的队列快照还是调用前的旧数据，不要立刻查队列验证，也不要承诺 100% 成功"。这段提示词是有意为之——早期 AI 写完就查旧快照，导致说出"没成功"的错话，这里从工具返回值层面做了约束。`drain_intents()` 负责把意图取走并清空，供前端执行。

**并发要点**：smolagents 的 `ToolCallingAgent` 用 `ThreadPoolExecutor` 并行执行工具，`threading.local` / `contextvars` 在子线程里读不到请求上下文。解决办法是"每次请求创建一组绑定了 `ctx` 的 Tool 实例"——上下文是实例属性，随工具一起被线程使用，请求之间天然隔离。这是踩过"线程池串话"的坑之后定下的设计。

## 四、必做功能③：CPS

CPS 分两块理解，答辩时要说清"这不是抢占式调度"。

### 4.1 优先级仲裁与协作式切换

`agent/cps.py` 做三件事：

1. `classify_priority()` 按话术分级：紧急（切歌）0 > 轮麦 1 > 队列 2 > 普通 3；
2. `CPSScheduler.run()` 按 `(优先级, 到达顺序)` 排序，用 `asyncio.Semaphore` 控制并发度，每个请求执行前后写 `switch_log`；
3. 单个请求异常被隔离，不影响其他请求（对应测试 `test_cps_isolates_failures`）。

**关键澄清**：这不是抢占式。Python asyncio 是协作式调度，这里实现的是"优先级排序 + 切换点让出 + 切换日志"。要说成抢占式是错的，真要抢占需要多进程或任务队列。这个诚实的边界说明反而是加分项。

## 五、加分项：子 Agent 层级调度

`agent/ktv_agent.py` 的 `build_specialist_agents()` 构造四个专职子 Agent，每个只拿自己职责范围内的工具：

| 子 Agent | 职责 | 拿到的工具 |
|---------|------|-----------|
| `song_finder` | 找歌、推荐 | 搜索、推荐 |
| `queue_manager` | 增删查队列 | 加歌、删歌、查队列 |
| `fair_scheduler` | 轮麦调度 | 统计、安排下一位、标记唱完 |
| `playback_controller` | 播放控制 | 播放、切歌（"唱/播放/下一首"） |

smolagents 的 `managed_agents` 参数会把子 Agent 包装成主 Agent 可调用的"工具"，主 Agent 通过 `build_agent()` 里追加的"子 Agent 使用说明"提示词负责任务分派。云端模式下每组工具来自 `build_cloud_tools()` 按职责分组的 `finder`/`queue`/`scheduler`/`playback`。

**为什么默认关闭**：每个子 Agent 是独立的一轮多步循环，token 消耗和延迟都成倍增加。单 Agent + 全量工具已经能完成同样的任务，演示更稳。所以默认 `tools=[]` + `managed_agents=[...]` 不启用，设置 `KTV_SUB_AGENTS=1` 才走层级模式。这个"能关掉"的设计说明你理解成本，而不是盲目堆功能。

## 六、硬性差异化：FairSing 公平轮麦

老师要求"在开源项目基础上新增一项独立的自定义功能，每位同学不一样"。本项目选的是 FairSing 公平轮麦，核心代码 `tools/fair_scheduler.py` 约 250 行，全部自研。

### 6.1 为什么算自定义功能

普通点歌系统只往队列尾部追加，不决定"谁先唱"。FairSing 引入演唱记录、等待时间、轮次状态三类数据，据此生成一个全序，还能回答"为什么是他"。这是开源项目原本没有的能力。

### 6.2 排序键的设计

```python
(是否已被安排, 演唱总次数, 最近一次演唱时间, 本轮是否唱过, user_id)
```

每一维都有明确理由：

- `是否已被安排` 放最前：防止同一人被连续安排两次（工程规则）；
- 次数越少越优先：公平性的主指标；
- 时间越早越优先：等得久的先唱，避免有人一直轮不到；
- 本轮是否唱过：次数相同时避免同一轮里同一个人唱两首；
- `user_id` 兜底：保证全序稳定，相同输入永远相同输出，可以直接写断言测试。

### 6.3 边界情况

| 情况 | 处理 |
|------|------|
| 成员离场 | `users.status='left'`，进 skipped，不参与排序 |
| 成员没点歌 | `pending_songs==0`，同样跳过 |
| 全都没歌 | 返回 `ok=False`，提示"没有可安排的歌手" |
| 同一人重复安排 | `schedule_state.scheduled_user_id` 标记，排序时压后 |
| 一轮结束 | `_maybe_advance_round()`：本轮有人唱过且所有有歌的人都唱过 → `round_no+1` |

等待时间的算法有个细节值得讲：唱过的人用最后一次 `sung_at`，从没唱过的人用 `joined_at`（进房时间），所以新来的人不会因为没记录就被当成"等了 0 分钟"。

### 6.4 页面上的"调度依据"面板

演唱队列右侧有一个实时面板，最多显示 4 位：歌手 / 已唱 / 等待时间 / 排名，第一行（下一位）高亮。数据来自当前房间真实队列：已唱次数取云端 `status='done'` 的记录，等待时间由入队 `created_at` 实时计算（2 秒刷新），排名按"已唱少优先、等待久优先"。房间没人时面板为空，不放模拟数据。这让老师能现场点几首歌、唱几首，看到"下一位真的是谁、系统凭什么这么排"。

## 七、数据链路：从两套队列打起来到唯一权威

这是整个项目最关键的架构决策，也是最能体现独立思考的地方。

**问题**：早期 AI 走本地 SQLite、手动点歌走云端，出现"AI 说没进队列、界面里却已经有了"的矛盾。根因是数据的"唯一真相"没定下来。

**方案**：云端 `ktv_room_queue` 是唯一权威队列。Agent 读前端传来的快照、写只输出 intents，由前端执行并回读云端。手动点歌与 AI 点歌从此共用一条队列。数据链路是：

- 用户手动点歌 → 前端 `addSongToQueue` 等 → 云端队列；
- AI 自然语言 → `/chat` → Agent 输出 intents → 前端执行 → 云端队列；
- 前端 2 秒轮询读回云端队列，两条路径看到的始终是同一份数据。

前端还有几处配套修复，都是踩坑后的产物：`playSongNow()` / `pinSongByTitle()` 处理"目标歌不在队列"的情况（先加入再播放/顶歌）；`normalizeSong()` 拆"歌名 - 歌手"脏数据；`cleanAiAnswer()` 兜底并去重，防止 AI 说出"没成功"。

## 八、部署与运行

交付版部署在 Render，`render.yaml` 配置 `autoDeploy: true`，git push main 分支即触发自动构建。启动命令是 `gunicorn wsgi:app --bind 0.0.0.0:$PORT`，健康检查 `/health`。

`wsgi.py` 是单端口入口，提供四个能力：根路径返回静态 `index.html`、`/chat` 处理 AI 对话 POST、`/health` 健康检查、`/api/wb/*` 把请求代理到 WorkBuddy 云服务。其中 `/api/wb/*` 代理是为了解决跨域：浏览器从 Render 域名请求 `ktv-room.app.workbuddy.host` 会被 CORS 挡掉，改走同域的 `/api/wb/*` 由后端转发，响应带 ACAO 头原样回传。

前端 `web/index.html` 里 SDK endpoint 用 `location.origin + '/api/wb'`（SDK 强制要求绝对 URL），AI 用同域 `fetch('/chat')`。本地开发时 localhost 可绕过 CORS 直连，但登录、房间、同房同步必须在正式 HTTPS 域名下才可用。

## 九、测试与验证

`pytest tests -q` 全通过，32 个用例：

- `test_scheduler.py`：三条公平规则、跳过规则、轮次推进、稳定排序、演示场景断言；
- `test_tools.py`：搜索、推荐、队列、标记唱完；
- `test_agent.py`：离线 Agent 多步循环、CPS 优先级顺序、异常隔离、服务降级。

每个用例用 `tmp_path` + `KTV_DB_PATH` 环境变量隔离数据库，互不干扰。调度算法测试不碰大模型，2 秒内跑完。线上也做了实测：页面 HTTP 200、`/health` 正常、`/chat` 代理可通，注册登录、创建/加入房间、同房同步、AI 点歌全部走通真实云服务。

## 十、答辩速查：老师问到哪，我指到哪

| 老师可能问 | 源码文件 | 关键函数/类 |
|-----------|---------|------------|
| 工作循环在哪 | `agent/ktv_agent.py` | `build_agent` / `extract_steps` |
| 框架循环读过吗 | `docs/source_analysis.md` | `_run_stream` / `_step_stream` |
| 工具怎么注册 | `agent/tool_registry.py` | `@tool` 反射 schema |
| CPS / 设备驱动 | `agent/cps.py` · `cps/` | `CPSScheduler` / `BaseDeviceDriver` |
| 子 Agent 怎么分层 | `agent/ktv_agent.py` | `build_specialist_agents` |
| FairSing 算法 | `tools/fair_scheduler.py` | 排序键 / `_maybe_advance_round` |
| AI 与手动队列一致 | `agent/cloud_tools.py` | `drain_intents` |
| 部署 / 云代理 | `wsgi.py` · `render.yaml` | `proxy_workbuddy` / gunicorn |

更完整的逐问逐答在 `docs/defense_questions.md`，完整开发记录在 `docs/development_log.md` 与 `docs/ai_conversations.md`。

## 十一、踩过的坑（独立思考的证据）

1. **Python 3.15 + smolagents 注解冲突** → 换 3.13 独立 venv，并在 requirements 写明版本约束。
2. **database is locked**：`seed_demo_scenario` 在写事务里再开连接 → 改成单连接完成所有插入。
3. **ToolCallingAgent 必须调用 final_answer** → 假模型冒烟测试发现并修正。
4. **意图识别顺序错误**："推荐并点歌"被识别成单纯点歌，还把歌名"朋友"误匹配出来 → 调整判断顺序 + 增加"先搜再点"兜底分支。
5. **线程池串话**：子 Agent 在线程池里执行时共享上下文会串 → 每请求独立的绑定 ctx 的 Tool 实例。
6. **AI 与手动队列分叉** → 云端唯一权威 + intents 模式。

每个坑都定位到根因并给出结构性修复，而不是绕过——这是"独立思考能力"最直接的证明。答辩时如果被问"你踩过最大的坑"，建议讲第 6 条或第 5 条，因为它们体现的是架构层面的判断力。
