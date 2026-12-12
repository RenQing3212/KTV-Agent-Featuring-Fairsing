# 材料摘要

本文用于追溯《源码理解文档》的事实来源。所有资料均来自项目仓库 KTV-Agent-Featuring-Fairsing，按顺序编号。

## 资料清单

1. `README.md` — 项目定位、目录结构、数据链路、云端表、Render 部署、FairSing 规则
2. `docs/development_log.md` — 阶段 0–6 开发日志、四个关键踩坑、待办
3. `docs/source_analysis.md` — smolagents 1.26.0 源码分析（工作循环、Tool、模型、Memory、子 Agent）
4. `docs/defense_questions.md` — 六类答辩问答（工作循环/工具/CPS/FairSing/子Agent/工程细节）
5. `docs/architecture.md` — 分层架构、一次请求完整链路、数据表、设备驱动层
6. `agent/ktv_agent.py` — Agent 装配主文件（ChatResult、build_specialist_agents、build_agent、extract_steps、KTVAgentService）
7. `agent/cloud_tools.py` — 云端意图工具（_CtxTool、10 个 Tool、build_cloud_tools、drain_intents）

## 可引用事实与出处

- Agent 底座：smolagents 1.26.0，选 ToolCallingAgent 而非 CodeAgent（source_analysis.md §4）
- 工作循环：MultiStepAgent._run_stream / _step_stream，max_steps=8（source_analysis.md §1）
- @tool 本质：读函数签名 + docstring 反射生成 JSON Schema（source_analysis.md §2）
- CPS：classify_priority 四级优先级，asyncio.Semaphore，协作式非抢占（defense_questions.md 三）
- 子 Agent：4 个（song_finder/queue_manager/fair_scheduler/playback_controller），managed_agents 参数，默认关闭 KTV_SUB_AGENTS=1 开启（ktv_agent.py L80-160）
- FairSing 排序键：(是否已安排, 演唱总次数, 最近演唱时间, 本轮是否唱过, user_id)，约 250 行自研（defense_questions.md 四）
- 云端意图模式：写工具只 emit intent，前端执行；drain_intents 取走意图（cloud_tools.py L64-77, L275-278）
- 工具数量：云端 10 个工具，本地模式 9 个（cloud_tools.py L267, defense_questions.md 二）
- 数据链路：云端 ktv_room_queue 唯一权威，2 秒轮询（README.md 数据链路）
- 部署：Render + gunicorn wsgi:app，git push 自动部署，Flask /api/wb 代理解决 CORS（README.md Render 部署）
- 测试：32 个 pytest 用例，2 秒内（defense_questions.md 六）
- 环境坑：Python 3.15 注解冲突换 3.13（development_log.md 阶段 1）
- 曲库：423 首（README.md 目录结构）；开发日志记 65 首为早期单机原型阶段
- 上线域名：ktv-agent-featuring-fairsing.onrender.com（README.md）
