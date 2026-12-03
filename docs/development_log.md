# 开发日志

## 阶段 0：技术选型

- 对比了两个方向：KTV 点歌 Agent / 个人照片回忆录 Agent。
- 放弃照片方向的原因：多模态图像理解 + 时间语义解析 + 人脸识别的链路太长，
  调试成本会挤占"读源码、理解框架"的时间，而后者才是核验重点。
- 选择 smolagents 作为开源底座：框架轻量（核心就是 agents.py / tools.py / models.py），
  工具调用和多步循环的实现可以完整读懂，符合"不为用框架而用框架"。

## 阶段 1：环境

- 本机默认 Python 3.15.2，`smolagents` 在 3.15 上出现 dataclass 注解兼容问题
  （`memory.py` 的 `ActionStep` 注解在惰性求值时把字段名 `dict` 解析成了方法）。
- 处理：用 miniconda 的 Python 3.13 建独立 venv，`smolagents 1.26.0` + `streamlit 1.68.0`。
- 教训：requirements.txt 里写明"不要用 3.15"。

## 阶段 2：数据层

- `database/db.py`：连接上下文管理器 + 建表 SQL（幂等）。
- `database/models.py`：所有 SQL 集中在这里，tools 层不写 SQL。
- `database/init_data.py`：导入 `data/songs.json`（65 首），并写入演示场景
  （张三 3 首 / 李四 1 首 / 王五 2 首 / 赵六 1 首，与设计文档一致）。

### 踩坑：database is locked

`seed_demo_scenario` 最初在 `with get_conn()` 里调用 `add_queue_item()`，
后者又开了一个连接 → 写锁冲突。改为：先只读解析 song_id，再用同一个连接完成所有插入。

## 阶段 3：业务工具层

- `song_search`：多条件 LIKE 检索，按热度排序。
- `song_recommend`：场景画像 + 加权打分（标签命中×3 + 风格命中×2 + 热度/50 + 语种匹配），
  分数可解释，答辩能逐项讲。
- `queue_manager`：加歌/删歌/查队列/开唱。
- `fair_scheduler`：FairSing 算法 + 轮次推进 + 标记唱完。

### 关键设计：稳定全序

排序键：

```python
(是否已被安排, 演唱总次数, 最近一次演唱时间, 本轮是否唱过, user_id)
```

最后用 `user_id` 兜底，保证相同输入永远得到相同输出 → 可以直接写断言测试。

## 阶段 4：Agent 层

- `prompt.py`：系统提示词，注入 room_id / 默认点歌人 / 成员列表。
- `tool_registry.py`：9 个 `@tool` 包装函数，只做参数整理 + JSON 序列化。
- `ktv_agent.py`：装配 ToolCallingAgent、从 `agent.memory.steps` 提取执行步骤、
  LLM 失败自动降级到离线规则 Agent。
- `offline_agent.py`：关键词规则驱动同一套工具，无 Key 也能演示完整工作循环。
- `cps.py`：优先级仲裁 + 协作式切换，记录 switch_log。

### 踩坑：ToolCallingAgent 必须调用 final_answer 才结束

假模型冒烟测试时返回纯文本，框架报
`The model output does not contain any JSON blob.`，
然后一路跑到 max_steps。确认框架行为后，冒烟脚本改为调用 `final_answer` 工具，循环正常终止。

### 踩坑：意图识别顺序

"推荐三首歌并加入队列"最初被 `加入` 抢先识别成"点歌"，
而且 `_pick_titles` 把歌名"朋友"从这句话里误匹配出来了。

修复：
1. 意图判断顺序改为 轮麦 → 标记 → 统计 → 删除 → 推荐 → 搜索 → 点歌 → 查队列；
2. `_handle_add` 在没有明确歌名时，先按歌手/语种搜索再点歌（真正的两步循环）。

## 阶段 5：界面

- Streamlit，左侧对话 + 右侧队列/轮麦面板 + 底部 CPS 演示与演唱记录。
- 对话下方用 expander 展开"执行过程"，把每一步工具调用和观察结果摊开
  ——这是让"工作循环"看得见的关键。
- 纯白背景、无阴影，减少视觉噪音。

## 阶段 6：测试

32 个用例全部通过：

- `test_scheduler.py`：三条公平规则、跳过规则、轮次推进、稳定排序、演示场景断言；
- `test_tools.py`：搜索/推荐/队列/标记唱完；
- `test_agent.py`：离线 Agent 多步循环、CPS 优先级顺序、异常隔离、服务降级。

## 待办 / 可继续做的

1. 真正的 LLM 联调记录（当前 LLM 路径只做了假模型冒烟验证）；
2. 子 Agent 层级模式（`KTV_SUB_AGENTS=1`）的端到端验证；
3. CPS 目前是协作式切换，若要真并发需要改成多进程 + 任务队列。
