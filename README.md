# KTV Agent · 声场

大模型驱动的智能点歌助手：自然语言点歌、多人房间协同、公平轮麦，以及可直接操作的 Web 前端。

## 唯一正式前端

**`web/index.html` 是本项目唯一正式前端。** 登录、房间、点歌、播放器、AI 对话、数据保存都在这一个页面里完成。`app.py`（Streamlit）只保留作 Agent 与本地 SQLite 工具的调试界面，不再作为交付入口。

## 能做什么

- **自然语言点歌**：说一句话完成点歌、删歌、顶歌、查队列、推荐、播放控制，后端由 DeepSeek + smolagents `ToolCallingAgent` 驱动，带步骤轨迹。
- **子 Agent 调度**：搜索、队列、轮麦、播放控制四个子 Agent 分工，由主 Agent 按意图调用。
- **AI 与手动同源**：AI 输出的点歌意图由前端执行，调用的函数和手动点歌完全相同，最终写入同一份云端队列。
- **FairSing 公平轮麦**：按演唱次数、等待时长、本轮是否已唱排序，结果稳定可复现。
- **多人房间同步**：同一房间的成员共享云端队列，点歌、顶歌、删除、唱完出队、进出房间事件实时可见（2 秒轮询）。
- **按账号保存数据**：收藏、点歌统计、个人展示名按登录账号隔离；队列归属按房间隔离。
- **曲库**：423 首，全部带试听地址；其中《素颜》使用仓库内的许嵩原唱音频。

## 目录结构

```
KTV-Agent/
├── serve_web.py                静态前端服务，端口 8510，支持音频 Range 请求
├── agent_chat_api.py           AI 对话 API，端口 8511，只输出操作意图
├── web/
│   ├── index.html              唯一正式前端：登录、房间、点歌、播放器、AI 对话
│   ├── songs_data.js           前端曲库数据（423 首）
│   └── audio/                  本地音频素材
├── agent/
│   ├── ktv_agent.py            Agent 装配、步骤提取、子 Agent 调度
│   ├── cloud_tools.py          云端意图工具：只读曲库/快照 + 写意图
│   ├── prompt.py               系统提示词（含云端模式约束）
│   ├── tool_registry.py        本地调试用的业务工具适配
│   ├── offline_agent.py        本地调试用的规则 Agent
│   └── api_config.py           API Key / Base URL 自动探测
├── app.py                      Streamlit 调试界面（非交付入口）
├── cps/                        可插拔设备驱动层（HTTP / 模拟器）
├── tools/                      纯 Python 业务工具：搜索、推荐、队列、轮麦、播放
├── database/                   SQLite 连接、模型、曲库导入（本地调试用）
├── data/songs.json             曲库元数据（423 首，唯一权威）
├── scripts/                    曲库与试听数据维护脚本
├── tests/                      单元测试
└── docs/                       架构、源码分析、开发日志、答辩准备
```

## 快速开始

环境建议 Python 3.10–3.13。不要用 3.15，smolagents 在该版本有注解兼容问题。

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
pytest tests -q                 # 不需要 API Key
```

启动正式链路：

```bash
python serve_web.py             # Web 前端 http://127.0.0.1:8510/index.html
python agent_chat_api.py        # AI API http://127.0.0.1:8511（本地调试）
```

`streamlit run app.py` 仅用于本地调试 SQLite 工具链，不是交付入口。

### 启用大模型

复制 `.env.example` 为 `.env`，填入：

```
KTV_API_KEY=你的key
KTV_API_BASE=https://api.deepseek.com/v1
KTV_MODEL_ID=deepseek-chat
```

`agent/api_config.py` 也会自动探测环境中已有的 `DEEPSEEK_API_KEY`。网页版 AI 对话依赖真实 LLM；未配置时会返回明确的错误提示，不会静默写入本地数据库。

## 数据链路（统一后）

```
用户手动点歌 ─┐
              ├─> web/index.html 的 addSongToQueue / removeSongFromQueueByTitle /
AI 自然语言 ──┘   pinSongByTitle / playNext
                         │
                         ▼
                 云端 ktv_room_queue   ← 唯一权威队列
                         ▲
                         │ 2 秒轮询读回
                         │
 agent_chat_api.py ── /chat ──> Agent（LLM + 4 子 Agent）
                         │       读：前端传来的云端队列快照
                         │       写：只输出 intents（add/remove/pin/play/next/finish）
                         └──────> 前端执行 intents，写回云端
```

要点：

1. **唯一权威队列**：云端 `ktv_room_queue`。本地 SQLite 的队列表只供 Streamlit 调试，正式链路不读写它。
2. **AI 不直接写队列**：`/chat` 请求带房间号、用户名和云端队列快照；Agent 用 `cloud_get_queue` 读快照，用 `cloud_add_songs` 等工具记录意图；响应返回 `intents`，由前端执行。
3. **并发隔离**：smolagents 用线程池并行执行工具，所以每次请求创建一组绑定上下文的 Tool 实例（`agent/cloud_tools.py`），请求之间不串话。
4. **曲库是静态参考数据**：以 `data/songs.json` 为唯一权威，`database` 的 songs 表和 `web/songs_data.js` 都由它派生；查询只读，不涉及队列状态。

### 云端表

WorkBuddy Cloud Service，应用 ID `wbapp_AWJTvF5vHq1wq2Fm0WyeW2`：

| 表 | 用途 |
|---|---|
| `ktv_rooms` / `ktv_room_members` / `ktv_room_queue` / `ktv_room_events` | 房间、成员、共享队列与事件 |
| `ktv_user_profiles` | 账号展示名 |
| `ktv_user_favorites` | 个人收藏 |
| `ktv_user_songs` | 个人点歌历史，用于统计点唱次数与最常唱 |

全部开启 RLS：队列仅同房 active 成员可见，删歌限本人或房主，个人数据仅本人可读写。

### AI API 地址

前端按当前页面域名自动选择：

- 本地 `127.0.0.1` / `localhost` → `http://127.0.0.1:8511`
- 其他域名 → `https://ktv-ai.app.workbuddy.host`（预留占位，尚未部署；部署后替换 `web/index.html` 里的 `AI_PUBLIC`）

未部署时 AI 对话窗状态栏会显示「公网 AI 后端未部署（占位地址）」，如实反映，不会假装在线。

**注意**：云服务的登录校验精确匹配 Origin，本地 `http://127.0.0.1:8510` 只能预览界面；真实注册、登录和同房同步需要在该应用保留的 HTTPS 域名下运行。

## FairSing 轮麦规则

1. 演唱次数最少的人优先；
2. 次数相同，等待时间最长的人优先；
3. 仍然相同，本轮还没唱过的人优先；
4. 已离场、或没有待唱歌曲的人跳过；
5. 已被安排但还没开唱的人，本轮不重复安排。

排序是稳定全序（末尾用 `user_id` 兜底），相同输入永远得到相同输出。

## 设计原则

- 唯一正式前端负责所有写操作；后端 AI 只做理解与决策，不持有第二份队列。
- `tools/` 不依赖 Agent 框架，可以脱离大模型单独测试（本地调试链路）。
- `agent/cloud_tools.py` 是网页链路的意图适配层，替换 Agent 框架不影响前端代码。
