# K歌助手 · KTV Agent

基于大语言模型与工具调用的智能点歌及多人公平轮麦系统。

用户可以用自然语言点歌、查队列、安排演唱顺序，Agent 会**真正调用工具**去改数据库，
而不是只生成一段文字回答。

## 核心功能

| 层次 | 能力 | 实现位置 |
|---|---|---|
| 基础必做 | 自然语言理解 + Agent 工作循环 | `agent/ktv_agent.py`（smolagents ToolCallingAgent） |
| 基础必做 | 工具使用（搜索/推荐/点歌/删歌/查队列/统计/轮麦） | `agent/tool_registry.py` → `tools/` |
| 基础必做 | CPS 并发处理与优先级切换 | `agent/cps.py` |
| 加分 | 子 Agent 分层调度（搜索 / 推荐 / 队列 / 轮麦） | `agent/ktv_agent.py` 的 `SUB_AGENTS` |
| 加分 | 搜索类型与子类型（按歌名/歌手/语种/风格/标签/难度） | `tools/song_search.py` |
| 自定义 | **FairSing 公平轮麦调度** | `tools/fair_scheduler.py` |

## 目录结构

```
KTV-Agent/
├── app.py                  Streamlit 界面
├── agent/
│   ├── ktv_agent.py        Agent 装配、步骤提取、服务入口
│   ├── prompt.py           系统提示词
│   ├── tool_registry.py    业务函数 → smolagents Tool 适配层
│   ├── offline_agent.py    离线规则 Agent（无 Key 时兜底 / 对照实现）
│   └── cps.py              优先级调度与上下文切换
├── tools/
│   ├── song_search.py      歌曲搜索
│   ├── song_recommend.py   场景推荐（加权打分）
│   ├── queue_manager.py    点歌队列
│   └── fair_scheduler.py   FairSing 调度算法
├── database/
│   ├── db.py               连接与建表
│   ├── models.py           数据模型与 SQL
│   └── init_data.py        曲库导入与演示场景
├── data/songs.json         65 首歌曲元数据
├── tests/                  32 个单元测试
└── docs/                   架构、源码分析、开发日志、答辩准备
```

## 快速开始

```bash
# 1. 创建环境（建议 Python 3.10 - 3.13，不要用 3.15，smolagents 在 3.15 上有注解兼容问题）
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

# 2. 安装依赖
pip install -r requirements.txt

# 3. 跑测试（不需要 API Key）
pytest tests -q

# 4. 启动界面
streamlit run app.py
```

### 启用 LLM 模式

复制 `.env.example` 为 `.env`，填入：

```
KTV_API_KEY=你的key
KTV_API_BASE=https://api.deepseek.com/v1
KTV_MODEL_ID=deepseek-chat
```

不填也能用：系统会自动切到**离线规则 Agent**，工作循环、工具调用、公平轮麦全部可用，
只是"理解用户意图"这一步由关键词规则完成，而不是大模型。

## FairSing 公平轮麦规则

1. 演唱次数最少的人优先；
2. 次数相同，等待时间最长的人优先；
3. 仍然相同，本轮还没唱过的人优先；
4. 已离场、或没有待唱歌曲的人跳过；
5. 工程补充：已被安排但还没开唱的人，本轮不重复安排（防止连续排到同一人）。

排序是稳定全序（末尾用 `user_id` 兜底），所以相同输入永远得到相同输出，可以直接写单元测试断言。

## 设计原则

- **大模型负责理解与选择工具，Python 负责执行业务，SQLite 负责持久化。**
- `tools/` 是纯 Python，不依赖任何 Agent 框架，所以可以脱离大模型做单元测试。
- `agent/tool_registry.py` 只是薄适配层，换掉 smolagents 不影响业务代码。
