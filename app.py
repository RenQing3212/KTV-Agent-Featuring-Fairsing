"""K歌助手 · KTV Agent —— Streamlit 前端。

界面只做三件事：
1. 把用户的话交给 Agent（LLM 或离线规则），展示最终回答；
2. 把 Agent 的每一步工具调用摊开展示，让人看得见"工作循环"；
3. 提供队列、公平轮麦、演唱统计的可视化面板。
"""

from __future__ import annotations

import html
import json

import streamlit as st

from agent.cps import CPSScheduler, make_requests
from agent.ktv_agent import KTVAgentService, get_llm_config
from agent.offline_agent import OfflineAgent
from database.init_data import bootstrap, reset_db
from database.models import (
    delete_queue_item,
    ensure_user,
    list_queue,
    list_records,
    list_users,
    set_user_status,
    start_singing,
)
from tools.fair_scheduler import get_singing_stats, mark_song_sung, rank_fair_order, schedule_next_singer

st.set_page_config(page_title="K歌助手 · KTV Agent", page_icon="🎤", layout="wide")

CUSTOM_CSS = """
<style>
.stApp { background: #ffffff; }
[data-testid="stSidebar"] { background: #fbfbfb; border-right: 1px solid #eeeeee; }
.block-container { padding-top: 2.2rem; max-width: 1400px; }
.ktv-title { font-size: 1.55rem; font-weight: 700; letter-spacing: .5px; margin-bottom: .1rem; }
.ktv-sub { color: #8a8a8a; font-size: .86rem; margin-bottom: 1rem; }
.ktv-card {
    border: 1px solid #eeeeee; border-radius: 10px;
    padding: .85rem .95rem; background: #ffffff; margin-bottom: .5rem;
}
.ktv-next { border-left: 3px solid #d94f4f; }
.ktv-rank { color: #b0b0b0; font-size: .8rem; }
.ktv-meta { color: #8a8a8a; font-size: .82rem; }
.ktv-badge {
    display: inline-block; padding: .1rem .5rem; border-radius: 999px;
    font-size: .74rem; border: 1px solid #e3e3e3; color: #666; margin-left: .4rem;
}
.ktv-step {
    border-left: 2px solid #e8e8e8; padding: .35rem .7rem; margin-bottom: .35rem;
    font-size: .84rem; color: #555;
}
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


@st.cache_resource
def _boot() -> dict:
    """建库 + 导入曲库 + 写入演示场景（只执行一次）。"""
    return bootstrap(demo=True)


_boot()

DEFAULT_USERS = ["张三", "李四", "王五", "赵六"]

# ---------------------------------------------------------------- 会话状态

if "room_id" not in st.session_state:
    st.session_state.room_id = 1
if "current_user" not in st.session_state:
    st.session_state.current_user = "张三"
if "messages" not in st.session_state:
    st.session_state.messages = []
if "service" not in st.session_state:
    st.session_state.service = None
if "pending_input" not in st.session_state:
    st.session_state.pending_input = ""


def get_service() -> KTVAgentService:
    service = st.session_state.service
    if service is None or service.room_id != st.session_state.room_id or service.current_user != st.session_state.current_user:
        service = KTVAgentService(
            room_id=st.session_state.room_id,
            current_user=st.session_state.current_user,
        )
        st.session_state.service = service
    return service


def _render_steps(steps: list[dict]) -> None:
    """把工作循环的每一步渲染成可读文本。"""
    visible = []
    for step in steps:
        calls = [
            c for c in step.get("tool_calls", []) if c.get("name") not in ("final_answer", None)
        ]
        if not calls and not step.get("error"):
            continue
        visible.append((step, calls))
    if not visible:
        return
    with st.expander(f"🔍 执行过程（{len(visible)} 步工具调用）", expanded=False):
        for step, calls in visible:
            for call in calls:
                args = call.get("arguments") or {}
                st.markdown(
                    f'<div class="ktv-step">第 {step["step"]} 步 · 调用 '
                    f"<b>{html.escape(str(call['name']))}</b>"
                    f"<br/><span class='ktv-meta'>{html.escape(json.dumps(args, ensure_ascii=False))}</span></div>",
                    unsafe_allow_html=True,
                )
                obs = step.get("observations") or ""
                if obs:
                    st.markdown(
                        f"<div class='ktv-step'>观察结果：{html.escape(obs[:300])}</div>",
                        unsafe_allow_html=True,
                    )
            if step.get("error"):
                st.warning(f"第 {step['step']} 步异常：{step['error']}")


# ---------------------------------------------------------------- 侧边栏

with st.sidebar:
    st.markdown("### 🎤 K歌助手")
    st.caption("KTV Agent · 工具调用 + FairSing 公平轮麦")

    st.number_input("房间号", min_value=1, max_value=99, key="room_id")

    users = list_users(st.session_state.room_id)
    active_names = [u["name"] for u in users if u["status"] == "active"]

    if active_names:
        index = (
            active_names.index(st.session_state.current_user)
            if st.session_state.current_user in active_names
            else 0
        )
        st.selectbox("当前点歌人", active_names, index=index, key="current_user")
    else:
        st.session_state.current_user = ""
        st.caption("房间里还没有人，先在下面添加。")

    with st.expander("成员管理"):
        new_name = st.text_input("添加成员", placeholder="例如 小明", key="new_member")
        col_a, col_b = st.columns(2)
        if col_a.button("加入", width="stretch"):
            if new_name.strip():
                ensure_user(st.session_state.room_id, new_name.strip())
                st.success(f"已加入 {new_name.strip()}")
                st.rerun()
        leave_name = st.selectbox("选择成员", ["—"] + [u["name"] for u in users], key="leave_name")
        if col_b.button("离场", width="stretch") and leave_name != "—":
            set_user_status(st.session_state.room_id, leave_name, "left")
            st.rerun()

    st.divider()
    cfg = get_llm_config()
    mode = "LLM 模式" if cfg["api_key"] else "离线规则模式"
    st.caption(f"运行模式：**{mode}**")
    st.caption(f"模型：`{cfg['model_id']}`")
    if not cfg["api_key"]:
        st.caption("未检测到 API Key，将使用离线规则 Agent 演示完整工作循环。")

    st.divider()
    if st.button("🧹 清空对话", width="stretch"):
        st.session_state.messages = []
        st.session_state.service = None
        st.rerun()
    if st.button("♻️ 重置演示数据", width="stretch"):
        reset_db(demo=True)
        st.session_state.messages = []
        st.session_state.service = None
        st.rerun()

# ---------------------------------------------------------------- 主区域

room_id = st.session_state.room_id
st.markdown('<div class="ktv-title">K歌助手 · KTV Agent</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="ktv-sub">自然语言点歌 · 工具自主调度 · FairSing 多人公平轮麦</div>',
    unsafe_allow_html=True,
)

chat_col, panel_col = st.columns([2.05, 1], gap="large")

# ---------------- 左：对话 ----------------
with chat_col:
    chat_box = st.container(height=520, border=False)
    with chat_box:
        if not st.session_state.messages:
            st.markdown(
                '<div class="ktv-card"><b>试试这样说：</b><br/>'
                "· 帮我找三首周杰伦比较经典的歌曲<br/>"
                "· 推荐几首适合朋友聚会的中文流行歌，加到我的点歌列表<br/>"
                "· 查看当前点歌列表<br/>"
                "· 帮我们四个人安排公平的演唱顺序<br/>"
                "· 张三唱完《晴天》了，下一位该谁</div>",
                unsafe_allow_html=True,
            )
        for message in st.session_state.messages:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
                if message.get("mode"):
                    st.caption(f"模式：{message['mode']}")
                if message.get("error"):
                    st.caption(f"⚠️ {message['error']}")
                _render_steps(message.get("steps", []))

    with st.form("chat_form", clear_on_submit=True):
        col_input, col_send = st.columns([5, 1])
        user_text = col_input.text_input(
            "输入",
            placeholder="想让 K歌助手做什么？",
            label_visibility="collapsed",
            key="chat_input",
        )
        submitted = col_send.form_submit_button("发送", width="stretch")

    if submitted and user_text.strip():
        text = user_text.strip()
        st.session_state.messages.append({"role": "user", "content": text})
        service = get_service()
        with st.spinner("Agent 正在执行..."):
            result = service.chat(text)
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": result.answer,
                "steps": result.steps,
                "mode": "LLM" if result.mode == "llm" else "离线规则",
                "error": result.error,
            }
        )
        st.rerun()

# ---------------- 右：队列与轮麦 ----------------
with panel_col:
    ranked = rank_fair_order(room_id)
    candidates = ranked["candidates"]
    if candidates:
        top = candidates[0]
        st.markdown(
            f'<div class="ktv-card ktv-next"><div class="ktv-meta">FairSing 建议下一位</div>'
            f'<div style="font-size:1.15rem;font-weight:700">{html.escape(top["name"])}</div>'
            f'<div class="ktv-meta">已唱 {top["total_sings"]} 首 · 等待 {top["wait_minutes"]} 分钟</div>'
            f'<div class="ktv-meta">{html.escape(top["reason"])}</div></div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div class="ktv-card ktv-next"><div class="ktv-meta">FairSing 建议下一位</div>'
            '<div class="ktv-meta">暂无可安排的歌手（队列为空或成员都没点歌）</div></div>',
            unsafe_allow_html=True,
        )

    col_s1, col_s2 = st.columns(2)
    if col_s1.button("安排下一位", width="stretch"):
        result = schedule_next_singer(room_id, apply=True)
        if result["ok"]:
            st.toast(f"已安排：{result['next_singer']['name']}")
        else:
            st.toast("暂时无法安排")
        st.rerun()
    if col_s2.button("刷新面板", width="stretch"):
        st.rerun()

    st.markdown("#### 点歌队列")
    items = list_queue(room_id)
    if not items:
        st.caption("队列为空。")
    for index, item in enumerate(items, start=1):
        left, mid, right = st.columns([4, 1.1, 0.9])
        tag = " 🎵演唱中" if item["status"] == "singing" else ""
        left.markdown(
            f"**{index}. 《{item['title']}》**{tag}  \n"
            f"<span class='ktv-meta'>{html.escape(item['artist'])} · "
            f"{html.escape(item['user_name'])}</span>",
            unsafe_allow_html=True,
        )
        if mid.button("唱完", key=f"done_{item['queue_id']}", width="stretch"):
            mark_song_sung(room_id, queue_id=item["queue_id"])
            st.rerun()
        if right.button("删", key=f"del_{item['queue_id']}", width="stretch"):
            delete_queue_item(item["queue_id"])
            st.rerun()

    st.markdown("#### 演唱统计")
    stats = get_singing_stats(room_id)
    if stats["ok"]:
        for singer in stats["singers"]:
            mark = " · 已离场" if singer["status"] != "active" else ""
            st.markdown(
                f"<div class='ktv-meta'><b>{html.escape(singer['name'])}</b>"
                f"<span class='ktv-badge'>已唱 {singer['total_sings']}</span>"
                f"<span class='ktv-badge'>等待 {singer['wait_minutes']} 分</span>"
                f"<span class='ktv-badge'>待唱 {singer['pending_songs']}</span>{mark}</div>",
                unsafe_allow_html=True,
            )
    else:
        st.caption("暂无歌手记录。")

    if ranked["skipped"]:
        st.caption(
            "已跳过：" + "、".join(f"{s['name']}（{s['reason']}）" for s in ranked["skipped"])
        )

# ---------------------------------------------------------------- 底部：CPS 并发演示

st.divider()
with st.expander("⚡ CPS 并发处理演示（多人同时说话，按优先级仲裁）", expanded=False):
    st.caption(
        "每行一条请求，格式「昵称：内容」。调度器按优先级（紧急 > 轮麦 > 队列 > 普通）排序执行，"
        "并记录每一次上下文切换。"
    )
    default_lines = (
        "张三：帮我找几首周杰伦的歌\n"
        "李四：先切歌，我这首唱不上去\n"
        "王五：帮我们安排公平的演唱顺序\n"
        "赵六：看看现在队列里有什么"
    )
    raw = st.text_area("请求列表", value=default_lines, height=120, label_visibility="collapsed")

    if st.button("并发处理这些请求", width="content"):
        pairs = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            if "：" in line:
                user, text = line.split("：", 1)
            elif ":" in line:
                user, text = line.split(":", 1)
            else:
                user, text = st.session_state.current_user or "访客", line
            pairs.append((user.strip(), text.strip()))

        requests = make_requests(pairs)
        scheduler = CPSScheduler(concurrency=1)

        async def handler(request):
            agent = OfflineAgent(st.session_state.room_id, request.user_name)
            result = agent.run(request.text)
            return {
                "request_id": request.request_id,
                "user_name": request.user_name,
                "priority": request.priority_label,
                "answer": result["answer"],
            }

        output = scheduler.run_sync(requests, handler)

        st.markdown("**实际派发顺序**")
        st.markdown(
            " → ".join(
                f"{rid}" for rid in output["dispatch_order"]
            )
            + "（"
            + "、".join(f"{r.request_id}={r.user_name}" for r in requests)
            + "）"
        )
        st.dataframe(
            [
                {
                    "请求": r["request_id"],
                    "用户": r["user_name"],
                    "优先级": r["priority"],
                }
                for r in requests
            ],
            width="stretch",
            hide_index=True,
        )
        for item in output["results"]:
            st.markdown(f"**{item['request_id']} · {item['user_name']}**")
            st.caption(item.get("answer") or item.get("error", ""))

# ---------------------------------------------------------------- 底部：演唱记录

with st.expander("📜 演唱记录（SQLite singing_records）", expanded=False):
    records = list_records(room_id)
    if records:
        st.dataframe(
            [
                {
                    "时间": r["sung_at"],
                    "歌手": r["user_name"],
                    "歌曲": r["title"],
                    "歌手名": r["artist"],
                    "轮次": r["round_no"],
                }
                for r in records
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("还没有演唱记录。")
