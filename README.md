# KTV Agent · 声场

大模型驱动的智能点歌助手：自然语言点歌、多人房间协同、公平轮麦。前端 + AI 后端**同域运行**，单端口单部署。

## 🚀 在线体验

**公网在线体验地址（Render 云部署）：**

```
https://ktv-agent-featuring-fairsing.onrender.com
```

- ✅ 零验证页，打开即登录页
- ✅ 登录/注册 → 本地 SQLite 鉴权（账号 + 密码，已实现重复注册提示）
- ✅ AI 自然语言点歌 → DeepSeek + smolagents ToolCallingAgent
- ✅ 多人房间同步 → `ktv_room_queue` 实时共享
- ⚠️ Render Free Tier 15 分钟无流量休眠，使用前先自己打开一次唤醒

---

## 架构总览

```
┌─────────────────────────────────────────────────────────────────┐
│                     Flask (wsgi.py)                             │
│                                                                 │
│  GET  /                  → web/index.html (静态前端)              │
│  GET  /songs_data.js     → 前端曲库                               │
│  GET  /health            → 健康检查                              │
│  POST /chat              → KTVAgentService (DeepSeek + smolagents)│
│  POST /schedule          → FairSing 公平轮麦算法                  │
│  POST /queue             → 队列操作                              │
│                                                                 │
│  ┌─────────────────── /api/wb/* ───────────────────────────┐    │
│  │                                                         │    │
│  │  SDK endpoint = location.origin + '/api/wb'              │    │
│  │                                                         │    │
│  │  前端 WorkBuddy Cloud SDK  → Flask 解析 → SQLite 本地实现 │    │
│  │                                                         │    │
│  │  ┌─ ktv_local_store.py ────────────────────────────┐    │    │
│  │  │  Supabase REST 兼容层：                          │    │    │
│  │  │    - URL path 提取表名                           │    │    │
│  │  │    - query string 解析 Supabase 操作符            │    │    │
│  │  │      (col=eq.val, col=like.*, col=order.desc)    │    │    │
│  │  │    - maybeSingle / limit / order 正确翻译        │    │    │
│  │  │    - ktv_user_favorites 自动 DISTINCT 去重       │    │    │
│  │  │    - created_at 存北京时区 +08:00                 │    │    │
│  │  └──────────────────────────────────────────────────┘    │    │
│  │                                                         │    │
│  │  ┌─ ktv_local_auth.py ─────────────────────────────┐    │    │
│  │  │  本地鉴权：                                       │    │    │
│  │  │    - signup: 注册（重复 → 中文提示"该账号已注册"） │    │    │
│  │  │    - signin: 登录（账号 + 密码）                  │    │    │
│  │  │    - session: JWT-like 本地 session              │    │    │
│  │  │    - getUser / signOut                            │    │    │
│  │  └──────────────────────────────────────────────────┘    │    │
│  │                                                         │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                 │
│  ┌───────────────── SQLite 本地数据库 ────────────────────┐    │
│  │  ktv_users                账号（username, password_hash）│    │
│  │  ktv_user_profiles        昵称 display_name              │    │
│  │  ktv_user_favorites       收藏（owner_id + song_title）  │    │
│  │  ktv_user_songs           点歌历史                       │    │
│  │  ktv_rooms / ktv_room_members   房间 + 成员              │    │
│  │  ktv_room_queue           演唱队列（status: waiting/done）│    │
│  │  ktv_room_events          房间事件日志                    │    │
│  └─────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┘
```

### 为什么叫 "ktv_local" 而不是 "WorkBuddy"？

**WorkBuddy Cloud Service 已永久下线**，全部替换成本地 Flask + SQLite。SDK 保留 `@tencent-ai/workbuddy-cloud-sdk` 仅因为前端接口统一 — 后端不再有任何外部云依赖。

Flask `/api/wb/*` 路由是一个完整的 **Supabase REST API 兼容层**：
- 解析 SDK 发的 Supabase 格式请求（`/rest/ktv_rooms?room_code=eq.123456&order=id.desc`）
- 翻译成本地 SQLite SQL
- 返回 SDK 期望的 `{data, error}` 格式
- 前端**零改动**就能继续用 WorkBuddy SDK

---

## 目录结构

```
KTV-Agent/
├── wsgi.py                      Render 生产入口（Flask 单端口）
├── serve_combined.py            本地演示入口（stdlib HTTP）
├── ktv_local_store.py           SQLite Supabase REST 兼容层（核心）
├── ktv_local_auth.py            本地鉴权（signup/signin/session）
├── render.yaml                  Render 部署配置
├── requirements.txt             依赖（flask + gunicorn + smolagents）
├── web/
│   ├── index.html               唯一正式前端（~15K 行）
│   │   SDK endpoint = location.origin + '/api/wb'
│   └── songs_data.js            前端曲库（423 首）
├── agent/
│   ├── ktv_agent.py             Agent 装配
│   ├── cloud_tools.py           云端意图工具
│   ├── prompt.py                系统提示词
│   ├── tool_registry.py         业务工具
│   └── api_config.py            API Key 自动探测
├── docs/                        架构、开发日志
└── ktv_local.db                 SQLite 数据库（自动创建）
```

---

## 快速开始（本地）

Python 3.10–3.13（不要 3.15，smolagents 注解兼容问题）。

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

启动（单端口 8510，同域）：

```bash
python serve_combined.py        # http://127.0.0.1:8510
```

启用大模型（可选，离线规则模式也能完整跑）：

```
# .env
KTV_API_KEY=你的deepseek key
KTV_API_BASE=https://api.deepseek.com/v1
KTV_MODEL_ID=deepseek-chat
```

---

## 前端 API 使用约定

### WorkBuddy SDK 覆盖

前端 `web/index.html` 里手动覆盖了 SDK 核心方法：

```javascript
// 所有 SDK auth 调用走 /api/wb/.cloud/auth/v1/*
cloud.auth.signInWithPassword = payload => _authPost('/v1/signin', payload);
cloud.auth.signUp            = payload => _authPost('/v1/signup', payload);
cloud.auth.getSession        = ()      => _authPost('/v1/user/me');
cloud.auth.getUser           = ()      => _authPost('/v1/user/me');
cloud.auth.signOut           = ()      => _authPost('/v1/user/signout');
cloud.auth.sendOtp           = payload => _authPost('/v1/verification', payload);

// 所有 database 调用走 /api/wb/.cloud/database/rest/<table>
// 返回值必须通过 _db() 解包 SDK 双层包装
const {data, error} = await _db(cloud.database.from('ktv_user_profiles')
  .select('display_name').eq('owner_id', uid).maybeSingle());
```

### `_db()` 解包函数

SDK 把后端 `{data, error}` 又包一层成 `{success, error, data: {data, error}}`，所有 `cloud.database` 调用必须套：

```javascript
function _unwrapSdk(res){
  if(!res||typeof res!=='object')return {data:null,error:res};
  // SDK 格式：{success, error, data: {data, error}}
  if('data' in res&&'error' in res){
    const d=res.data;
    if(d&&typeof d==='object'&&('data' in d||'error' in d)) return d;
  }
  return res;
}
async function _db(promise){return _unwrapSdk(await promise);}
```

### `loadFavorites` 必须加 owner_id 过滤

**严禁** 无过滤查询 `ktv_user_favorites` — 会拉全库所有用户的收藏：

```javascript
// ✅ 正确：按 owner_id 过滤
const {data, error} = await _db(cloud.database.from('ktv_user_favorites')
  .select('song_title').eq('owner_id', uid));

// ❌ 错误：无 owner_id 过滤会显示别人的收藏
const {data, error} = await _db(cloud.database.from('ktv_user_favorites')
  .select('song_title'));
```

---

## FairSing 轮麦规则

1. 演唱次数最少的人优先
2. 次数相同，等待时间最长的人优先
3. 仍然相同，本轮还没唱过的人优先
4. 已离场、或没有待唱歌曲的人跳过
5. 已被安排但还没开唱的人，本轮不重复安排

稳定全序排序（末尾 `user_id` 兜底），相同输入永远相同输出。

### 调度触发时机

- 每首歌唱完（`playNext` → `POST /schedule`）
- 顶歌后（`pinSongByTitle` → `POST /schedule`）
- 点歌到队列第一位时

---

## 数据库 Schema

```sql
-- 鉴权
CREATE TABLE ktv_users (
  id TEXT PRIMARY KEY,           -- UUID
  username TEXT UNIQUE NOT NULL,  -- 账号（邮箱或手机号）
  password_hash TEXT NOT NULL,    -- SHA256
  created_at TEXT
);

-- 个人资料
CREATE TABLE ktv_user_profiles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT UNIQUE,           -- → ktv_users.id
  display_name TEXT,              -- 昵称（头像从这里取末字/前2字母）
  login_id TEXT                   -- 掩码显示用
);

-- 收藏
CREATE TABLE ktv_user_favorites (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT,                  -- → ktv_users.id（必须加此过滤查询）
  song_title TEXT UNIQUE          -- 一首歌只能收藏一次
);

-- 房间
CREATE TABLE ktv_rooms (
  room_code TEXT PRIMARY KEY,     -- 6 位数字
  name TEXT,
  owner_id TEXT,
  fair_mode INTEGER DEFAULT 1
);

-- 房间成员
CREATE TABLE ktv_room_members (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  room_code TEXT,
  user_id TEXT,
  display_name TEXT,
  active INTEGER DEFAULT 1,
  joined_at TEXT,
  updated_at TEXT
);

-- 演唱队列
CREATE TABLE ktv_room_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  room_code TEXT,
  user_id TEXT,
  song_title TEXT,
  artist TEXT,
  duration INTEGER,
  singer TEXT,
  position INTEGER,
  pinned INTEGER DEFAULT 0,
  status TEXT DEFAULT 'waiting',  -- 'waiting' | 'done'
  created_at TEXT,                -- 北京时区 +08:00
  finished_at TEXT
);

-- 事件日志
CREATE TABLE ktv_room_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  room_code TEXT,
  type TEXT,                      -- 'pin' | 'finish' | 'enter' | 'add'
  message TEXT,
  created_at TEXT
);
```

---

## Render 云部署

自动部署 — `git push main` 即触发构建。

**服务配置**（render.yaml）：
- Build: `pip install -r requirements.txt`
- Start: `gunicorn wsgi:app --bind 0.0.0.0:$PORT`
- Region: Singapore
- Plan: Free

### ⚠️ 关键：必须配 Turso 云数据库

Render Free Tier 用**临时文件系统** — 15 分钟无流量休眠 → 容器销毁 → 本地 SQLite 文件丢失。
**不配 Turso = 每次唤醒后数据库是空的**，新注册的账号/收藏/房间全没了。

#### Turso 注册（5 分钟，免费额度足够课程用）

```
1. 打开 https://turso.tech → Sign up with GitHub
2. 创建数据库：
   点击 "Create new database" → 名字填 ktv-agent → Region 选 Singapore（离 Render 最近）
3. 拿到两个值：
   TURSO_DATABASE_URL = libsql://ktv-agent-xxx.turso.io
   TURSO_AUTH_TOKEN   = 一长串密钥（点击 "Generate token" 复制）
```

#### Render 环境变量

Render 控制台 → 你的服务 → Environment：

```
DEEPSEEK_API_KEY = sk-你的deepseek key
TURSO_DATABASE_URL = libsql://ktv-agent-xxx.turso.io
TURSO_AUTH_TOKEN   = （刚才复制的那串）
```

保存后 Render 会**自动重新部署**（env 变更触发 rebuild）。启动时：
- `ensure_schema()` 自动在 Turso 上建 8 张表（`CREATE TABLE IF NOT EXISTS`）
- 不再创建本地 SQLite 文件
- 所有账号/收藏/房间数据永久存在 Turso 云上

#### 本地开发不受影响

本地没配 `TURSO_DATABASE_URL` 环境变量 → 自动回退 `./ktv_local.db`，零改动。

**环境变量优先级**：`TURSO_DATABASE_URL` 存在 → Turso；不存在 → 本地 SQLite。

---

## 已知坑 & 避坑指南

| 坑 | 现象 | 解法 |
|----|------|------|
| `created_at` 无时区 | 前端 Date.parse 当 UTC → +8h 偏移 → 等待时间显示 480 min | `_now_iso()` 存 `+08:00`，前端旧数据补丁 |
| `maybeSingle` 返回数组 | `USER_PROFILE.display_name` undefined → 头像显示 `TE`（邮箱前缀） | `Array.isArray(data) ? data[0] : data` |
| 收藏没加 owner_id | 新建账号显示 1 首收藏（别人的） | loadFavorites/cloudFavSync 都加 `.eq('owner_id', uid)` |
| pin 不写云端 pinned 字段 | 多次顶歌后"失效" | pinSongByTitle 先清所有 pinned=false，再设目标 true，最后重排 position |
| `_NEXTING` 锁泄漏 | 手动切歌无反应（锁没释放） | finally 里 `_NEXTING=false`，cloud_id falsy 时跳过云端写 |
| `cloudQueueFinish(undefined)` | 乐观项没 cloud_id → 云端报 INTEGRITY 错 | `if(done.cloud_id)` 才写 |
| 搜索只在推荐缓存里搜 | 切到"推荐"tab 后搜索失败 | 关键词优先：有 q 时忽略 filter，全 SONGS 库搜 |
| SDK 双层包装 | `data.length=undefined` | 所有 `cloud.database` 调用套 `_db()` |
| 推荐固定 6 首 | 每次 renderSongs 被轮询重新抽 → 按钮抖动 | 切到推荐才抽，缓存 `recommendKey` 控制 |
| WorkBuddy CORS OPTIONS 403 | 本地 localhost 能绕过，Render 不行 | 所有请求走同域 `/api/wb/*` 代理（已固化，不用再改） |

---

## License

MIT — 课程项目演示用，曲库版权归原唱片公司所有。
