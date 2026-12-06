# KTV Agent · 声场

大模型驱动的智能点歌助手：自然语言点歌、多人房间协同、公平轮麦，以及可直接操作的 Web 前端。

Agent 会真正调用工具去读写数据库和队列，而不是只输出文字建议。

## 能做什么

- **自然语言点歌**：说一句话完成点歌、删歌、查队列、推荐、播放控制，后端由 DeepSeek + smolagents `ToolCallingAgent` 驱动，带步骤轨迹。
- **子 Agent 调度**：搜索、队列、轮麦、播放控制四个子 Agent 分工，由主 Agent 按意图调用；推荐以工具形式提供。
- **FairSing 公平轮麦**：按演唱次数、等待时长、本轮是否已唱排序，结果稳定可复现。
- **Web 前端**：登录注册、创建/加入房间、主题歌单、搜索、收藏、顶歌、删除、音频播放与进度拖动、AI 对话窗。
- **多人房间同步**：同一房间的成员共享云端队列，点歌、顶歌、删除、唱完出队、进出房间事件实时可见（2 秒轮询）。
- **按账号保存数据**：收藏、点歌统计、个人展示名按登录账号隔离；队列归属按房间隔离。
- **曲库**：423 首，全部带试听地址；其中《素颜》使用仓库内的许嵩原唱音频。

## 目录结构

```
KTV-Agent/
├── app.py                      Streamlit 界面（Agent 调试与演示）
├── serve_web.py                静态前端服务，端口 8510，支持音频 Range 请求
├── agent_chat_api.py           AI 对话与点歌 API，端口 8511
├── web/
│   ├── index.html              主页面：登录、房间、点歌、播放器、AI 对话
│   ├── songs_data.js           前端曲库数据（423 首）
│   └── audio/                  本地音频素材
├── agent/
│   ├── ktv_agent.py            Agent 装配、步骤提取、子 Agent 调度
│   ├── prompt.py               系统提示词
│   ├── tool_registry.py        业务函数 → smolagents Tool 适配
│   ├── offline_agent.py        无 API Key 时的规则 Agent
│   ├── cps.py                  优先级调度与上下文切换（旧接口）
│   └── api_config.py           API Key / Base URL 自动探测
├── cps/                        可插拔设备驱动层（HTTP / 模拟器）
├── tools/                      纯 Python 业务工具：搜索、推荐、队列、轮麦、播放
├── database/                   SQLite 连接、模型、曲库导入
├── data/songs.json             曲库元数据（423 首）
├── scripts/                    曲库与试听数据维护脚本
├── tests/                      单元测试
└── docs/                       架构、源码分析、开发日志、答辩准备
```

## 快速开始

环境建议 Python 3.10–3.13。不要用 3.15，smolagents 在该版本有注解兼容问题。

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
pytest tests -q                 # 不需要 API Key
```

启动三个入口，按需选择：

```bash
streamlit run app.py            # Agent 调试界面
python serve_web.py             # Web 前端 http://127.0.0.1:8510/index.html
python agent_chat_api.py        # AI 对话 API http://127.0.0.1:8511
```

### 启用大模型

复制 `.env.example` 为 `.env`，填入：

```
KTV_API_KEY=你的key
KTV_API_BASE=https://api.deepseek.com/v1
KTV_MODEL_ID=deepseek-chat
```

`agent/api_config.py` 也会自动探测环境中已有的 `DEEPSEEK_API_KEY`。两者都没有时，系统切到离线规则 Agent：工具调用、队列和轮麦照常工作，只是意图识别由关键词规则完成。

## 数据链路

曲库以 `data/songs.json` 为准，导入 SQLite 供 Agent 工具查询；`web/songs_data.js` 是前端使用的派生副本。新增歌曲或补试听地址时，`scripts/` 下的脚本会同步这两处，保证前后端一致。

云端使用 WorkBuddy Cloud Service（应用 ID `wbapp_AWJTvF5vHq1wq2Fm0WyeW2`）：

| 表 | 用途 |
|---|---|
| `ktv_rooms` / `ktv_room_members` / `ktv_room_queue` / `ktv_room_events` | 房间、成员、共享队列与事件 |
| `ktv_user_profiles` | 账号展示名 |
| `ktv_user_favorites` | 个人收藏 |
| `ktv_user_songs` | 个人点歌历史，用于统计点唱次数与最常唱 |

全部开启 RLS：队列仅同房 active 成员可见，删歌限本人或房主，个人数据仅本人可读写。

**注意**：云服务的登录校验精确匹配 Origin，本地 `http://127.0.0.1:8510` 只能预览界面；真实注册、登录和同房同步需要在该应用保留的 HTTPS 域名下运行。

## FairSing 轮麦规则

1. 演唱次数最少的人优先；
2. 次数相同，等待时间最长的人优先；
3. 仍然相同，本轮还没唱过的人优先；
4. 已离场、或没有待唱歌曲的人跳过；
5. 已被安排但还没开唱的人，本轮不重复安排。

排序是稳定全序（末尾用 `user_id` 兜底），相同输入永远得到相同输出。

## 设计原则

- 大模型负责理解意图和选择工具，Python 负责执行业务，SQLite / 云端数据库负责持久化。
- `tools/` 不依赖 Agent 框架，可以脱离大模型单独测试。
- `agent/tool_registry.py` 是薄适配层，替换 Agent 框架不影响业务代码。
