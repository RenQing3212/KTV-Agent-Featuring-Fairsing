# KTV Agent · 声场

大模型驱动的智能点歌助手：自然语言点歌、多人房间协同、公平轮麦。前端 + AI 后端**同域运行**，单端口单部署。

## 🚀 在线体验

**答辩用的公网地址（Render 云部署）：**

```
https://ktv-agent-featuring-fairsing.onrender.com
```

- ✅ 零验证页，打开即登录页
- ✅ 登录/注册 → WorkBuddy 云服务（手机号验证码）
- ✅ AI 自然语言点歌 → DeepSeek + smolagents ToolCallingAgent
- ✅ 多人房间同步 → 云端 `ktv_room_queue` 实时共享
- ⚠️ 免费 tier 15 分钟无流量休眠，**答辩前先自己打开一次唤醒**

### 为什么需要 Flask 代理？

WorkBuddy 云服务（`ktv-room.app.workbuddy.host`）对浏览器 CORS OPTIONS 预检返回 **403**（不返回 ACAO 头）。本地 `localhost` 因为浏览器宽松策略能绕过，但 Render 的 `onrender.com` 域名不行。

**解决方案**：前端请求同域 `/api/wb/*`，Flask 在后端代理转发到 `workbuddy.host`——同域请求，零 CORS 问题。

```
浏览器 → /api/wb/.cloud/auth/v1/signin
       → Flask wsgi.py proxy_workbuddy()
       → https://ktv-room.app.workbuddy.host/.cloud/auth/v1/signin
       → 响应带 ACAO 头 → Flask 原样转发回浏览器
```

---

## 目录结构

```
KTV-Agent/
├── wsgi.py                      Render 生产入口（Flask 单端口）
│                                / 静态 index.html
│                                /chat AI 对话 POST
│                                /health 健康检查
│                                /api/wb/* → WorkBuddy 代理
├── serve_combined.py            本地演示入口（stdlib HTTP，单端口）
├── render.yaml                  Render 部署配置
├── requirements.txt             Render 生产依赖（flask + gunicorn + smolagents）
├── start_all.ps1                本地一键启动（端口 + localtunnel）
├── web/
│   ├── index.html               唯一正式前端（~15K 行）
│   │   SDK endpoint = location.origin + '/api/wb'（绝对 URL，SDK 强制）
│   │   AI_API = ''（同域 fetch('/chat')）
│   ├── songs_data.js            前端曲库（423 首）
│   └── audio/                   本地音频素材
├── agent/
│   ├── ktv_agent.py             Agent 装配、子 Agent 调度
│   ├── cloud_tools.py           云端意图工具（只读快照 + 输出 intents）
│   ├── prompt.py                系统提示词（云端模式约束）
│   ├── tool_registry.py         业务工具适配
│   └── api_config.py            API Key / Base URL 自动探测
├── tools/                       纯 Python 业务工具：搜索、推荐、队列、轮麦
├── cps/                         可插拔设备驱动层（HTTP / 模拟器，可选）
├── database/                    SQLite（本地调试用）
├── scripts/                     曲库维护脚本
├── tests/                       pytest 单元测试
└── docs/                        架构、开发日志、答辩准备
```

**废弃但保留的文件**：`serve_web.py`（旧静态服务）、`agent_chat_api.py`（旧独立 AI API）、`app.py`（Streamlit 调试，非交付）。

---

## 快速开始（本地）

Python 3.10–3.13（不要 3.15，smolagents 注解兼容问题）。

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

启用大模型（复制 `.env.example` → `.env`）：

```
KTV_API_KEY=你的deepseek key
KTV_API_BASE=https://api.deepseek.com/v1
KTV_MODEL_ID=deepseek-chat
```

启动（单端口 8510，同域）：

```bash
python serve_combined.py        # 本地预览 http://127.0.0.1:8510
```

一键启动 + 本地 tunnel（给同学访问）：

```powershell
.\start_all.ps1
# 打印 PUBLIC URL → 发给同学
```

---

## 数据链路

```
用户手动点歌 ─┐
              ├─> web/index.html 的 addSongToQueue / removeSongFromQueue
AI 自然语言 ──┘   pinSongByTitle / playNext
                         │
                         ▼
                 云端 ktv_room_queue   ← 唯一权威队列
                         ▲
                         │ 2 秒轮询读回
                         │
 wsgi.py /chat ──> Agent（DeepSeek + 4 子 Agent）
                         │ 读：前端传来的云端队列快照
                         │ 写：只输出 intents（add/remove/pin/play）
                         └──────> 前端执行 intents，写回云端
```

### 云端表（WorkBuddy Cloud Service）

| 表 | 用途 |
|---|---|
| `ktv_rooms` / `ktv_room_members` / `ktv_room_queue` / `ktv_room_events` | 房间、成员、共享队列与事件 |
| `ktv_user_profiles` | 账号展示名 |
| `ktv_user_favorites` | 个人收藏 |
| `ktv_user_songs` | 个人点歌历史 |

全部开启 RLS：队列仅同房 active 成员可见，删歌限本人或房主，个人数据仅本人可读写。

### AI 后端（同域，Render 部署）

前端 `fetch('/chat')` → wsgi.py `/chat` 路由 → `agent.ktv_agent` → DeepSeek API。

- **同域零跨域**：`AI_API=''` 空字符串 = 同域
- **Flask 代理 WorkBuddy**：`/api/wb/*` 转发到 `ktv-room.app.workbuddy.host`
- **SDK endpoint**：`location.origin + '/api/wb'`（SDK 强制要求绝对 URL）

### 本地开发 vs 云部署的差异

| | 本地 `127.0.0.1` | Render `onrender.com` |
|---|---|---|
| SDK endpoint | 直连 `workbuddy.host`（localhost 绕过 CORS） | `location.origin + '/api/wb'` → Flask 代理 |
| AI API | 同域 `fetch('/chat')` | 同域 `fetch('/chat')` |
| WorkBuddy CORS | 浏览器宽松策略绕过 | Flask `/api/wb/*` 代理转发 |

---

## FairSing 轮麦规则

1. 演唱次数最少的人优先
2. 次数相同，等待时间最长的人优先
3. 仍然相同，本轮还没唱过的人优先
4. 已离场、或没有待唱歌曲的人跳过
5. 已被安排但还没开唱的人，本轮不重复安排

稳定全序排序（末尾 `user_id` 兜底），相同输入永远相同输出。

---

## Render 部署（答辩用）

自动部署——git push main 分支即触发构建。

**服务配置**（render.yaml）：
- Build: `pip install -r requirements.txt`
- Start: `gunicorn wsgi:app --bind 0.0.0.0:$PORT`
- Health: `/health`
- Region: Singapore
- Plan: Free

**环境变量（在 Render 控制台配置）**：
```
DEEPSEEK_API_KEY = sk-你的deepseek key
```

**部署步骤**：
1. GitHub 授权 Render 访问 `KTV-Agent-Featuring-Fairsing`
2. New → Web Service → 选仓库
3. Environment Variables 加 `DEEPSEEK_API_KEY`
4. Create Web Service → 等构建 → 拿到 `xxx.onrender.com` URL

**本地测试**：
```bash
pytest tests -q                   # 单元测试（不需要 API Key）
python serve_combined.py          # 本地预览 http://127.0.0.1:8510
```
