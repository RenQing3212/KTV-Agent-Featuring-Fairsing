# smolagents 源码分析（基于 1.26.0）

本文件记录实际阅读 + 运行时验证得到的关键结论，用于答辩时回答"框架到底做了什么"。

## 1. 工作循环在哪

入口 `MultiStepAgent.run()`（`agents.py`）：

```python
def run(self, task, stream=False, ...):
    self.task = task
    ...
    steps = list(self._run_stream(task=self.task, max_steps=max_steps, images=images))
```

核心循环在 `_run_stream()`：

```python
for _ in range(max_steps):
    ...
    for output in self._step_stream(action_step):
        ...
```

`_step_stream()` 里做的事情，就是"工作循环"的全部：

1. `input_messages = self.write_memory_to_messages()`：把历史步骤拼成对话
2. `chat_message = self.model.generate(input_messages, tools_to_call_from=self.tools_and_managed_agents)`
3. 解析 `chat_message.tool_calls` → 校验参数 → 执行工具
4. 把工具结果写回 `ActionStep.observations`
5. 如果工具调用是 `final_answer`，终止循环

**结论**：框架帮我省掉的是第 1、2、3 步的胶水代码（约 200~300 行），
第 4、5 步和我的业务逻辑没有关系。

## 2. Tool 怎么定义和注册

`Tool` 基类的关键字段（`tools.py`）：

| 字段 | 含义 |
|---|---|
| `name` | 工具名，模型用它来调用 |
| `description` | 给模型看的功能说明 |
| `inputs` | 参数的 JSON Schema |
| `output_type` | 返回类型 |
| `forward()` | 真正的执行入口 |

`@tool` 装饰器的实现（`tools.py`）：

```python
def tool(tool_function: Callable) -> Tool:
    tool_json_schema = get_json_schema(tool_function)["function"]
    class SimpleTool(Tool):
        def __init__(self):
            self.is_initialized = True
    SimpleTool.name = tool_json_schema["name"]
    SimpleTool.description = tool_json_schema["description"]
    SimpleTool.inputs = tool_json_schema["parameters"]["properties"]
    SimpleTool.output_type = tool_json_schema["return"]["type"]
    ...
```

**结论**：`@tool` 本质是"读函数签名 + docstring，反射生成 JSON Schema"。
所以工具函数必须写类型注解和带 `Args:` 的 docstring。

运行时验证：本项目 9 个工具全部注册成功，参数自动解析为：

```
search_songs  | ['keyword', 'artist', 'language', 'genre', 'tag', 'difficulty_max', 'limit']
add_songs_to_queue | ['room_id', 'song_titles', 'user_name']
...
```

## 3. 模型怎么调用

`ApiModel.generate()` → `_prepare_completion_kwargs()`：
把 tools 列表转成 OpenAI 的 `tools` 参数（function calling 格式），
再解析返回的 `tool_calls` 成 `ChatMessage`。

`OpenAIServerModel(model_id, api_base, api_key)` 可以指向任意 OpenAI 兼容服务，
所以换成 DeepSeek / 通义 / 本地 vLLM 都不用改代码，只改环境变量。

## 4. 工具怎么执行

`ToolCallingAgent` 走 JSON 工具调用；
`CodeAgent` 让模型写 Python 代码，交给 `LocalPythonExecutor` 执行（沙箱白名单）。

**我选择 ToolCallingAgent 的原因**：
- 行为可预测，每一步都是明确的 `{name, arguments}`，日志好读；
- 不需要给解释器配 `additional_authorized_imports` 白名单；
- 我的业务是数据库增删查，用不到"写代码"的表达力。

## 5. Memory 怎么保存上下文

`AgentMemory.steps` 是一个 `MemoryStep` 列表，简单类型：

- `SystemPromptStep`：系统提示词
- `TaskStep`：用户任务
- `ActionStep`：一步动作，字段包括
  `step_number` / `tool_calls` / `observations` / `is_final_answer` / `error` / `token_usage`
- `PlanningStep`：如果开了 `planning_interval`

本项目的 `extract_steps()` 就是把 `ActionStep` 转成前端能渲染的 dict。

## 6. 子 Agent

`MultiStepAgent.__init__` 的 `managed_agents` 参数：传进去的子 Agent 会被包装成
一类特殊工具，主 Agent 调用它时，子 Agent 内部再跑一遍自己的 `run()`。

本项目 `build_specialist_agents()` 构造了 3 个子 Agent
（song_finder / queue_manager / fair_scheduler），默认不启用，
设置 `KTV_SUB_AGENTS=1` 后走层级调度模式。

## 7. 运行时踩到的一个坑

`ToolCallingAgent` **不接受"纯文本"作为结束**：模型必须调用 `final_answer` 工具才算终止。
我用假模型做冒烟测试时，返回纯文本会得到：

```
Error while parsing tool call from model output: The model output does not contain any JSON blob.
```

排查方式：直接看 `agents.py` 里 `_step_stream` 的解析分支，
以及 `MultiStepAgent._setup_tools` 里自动加入的 `FinalAnswerTool`。
