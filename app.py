"""K歌助手 · KTV Agent —— 产品级界面。

多页面 Tab 结构 + 紫/深紫 KTV 风格 + CPS 物理仿真联动。
"""

from __future__ import annotations

import html
import json
import random
import re
from datetime import datetime
from pathlib import Path

import streamlit as st

from agent.cps import CPSScheduler, make_requests
from agent.ktv_agent import KTVAgentService, get_llm_config, save_llm_config
from cps.simulator import (
    DEVICE_LABELS,
    init_room_devices,
    list_events,
    on_song_finish,
    on_song_start,
    perceive_room,
    read_all,
    send_command,
    start_alarm_daemon,
)
from database.init_data import bootstrap, reset_db
from database.models import (
    delete_queue_item,
    ensure_room,
    ensure_user,
    get_room,
    get_user_by_name,
    list_queue,
    list_records,
    list_users,
    set_user_status,
    start_singing,
)
from tools.fair_scheduler import get_singing_stats, mark_song_sung, rank_fair_order, schedule_next_singer

# ===================================================================== 内联 SVG 图标（不使用 emoji 作图标）

ICONS: dict[str, str] = {
    "mic": '<path d="M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/>'
           '<path d="M19 10a7 7 0 0 1-14 0"/><path d="M12 17v4"/><path d="M8 21h8"/>',
    "user": '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "users": '<path d="M17 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9.5" cy="7" r="4"/>'
             '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13A4 4 0 0 1 16 11"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
    "sparkle": '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>'
               '<path d="M18.5 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
    "bolt": '<path d="M13 2 4 14h6l-1 8 9-12h-6l1-8z"/>',
    "flask": '<path d="M9.5 3h5"/><path d="M10 3v5.2L4.9 17.4A2 2 0 0 0 6.7 20.5h10.6a2 2 0 0 0 1.8-3.1L14 8.2V3"/>'
             '<path d="M7.2 14.5h9.6"/>',
    "chat": '<path d="M21 12a8 8 0 0 1-8 8H8l-5 3 1.4-4.6A8 8 0 1 1 21 12z"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20.5 20.5 16.6 16.6"/>',
    "music": '<path d="M9 18V5.5l11-2V16"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
    "key": '<circle cx="7.5" cy="15.5" r="4.5"/><path d="M11 12 20.5 2.5"/><path d="M17.5 5.5 20 8"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
            '<path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/>',
    "refresh": '<path d="M20.5 12a8.5 8.5 0 1 1-2.6-6.1"/><path d="M21 3v5.5h-5.5"/>',
    "logout": '<path d="M14 4h-8a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h8"/><path d="M17 16l4-4-4-4"/><path d="M21 12H10"/>',
    "login": '<path d="M10 4h8a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-8"/><path d="M7 16l-4-4 4-4"/><path d="M3 12h11"/>',
    "home": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5.5 9.5V21h13V9.5"/><path d="M10 21v-6h4v6"/>',
    "door": '<path d="M14 3H6.5A1.5 1.5 0 0 0 5 4.5v15A1.5 1.5 0 0 0 6.5 21H14"/>'
            '<path d="M18 8l4 4-4 4"/><path d="M22 12H10"/>',
    "chart": '<path d="M4 20h16"/><rect x="6" y="11" width="3" height="6" rx="1"/>'
             '<rect x="11" y="7" width="3" height="10" rx="1"/><rect x="16" y="13" width="3" height="4" rx="1"/>',
    "target": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.4"/>',
    "play": '<path d="M7 4.5 19 12 7 19.5z"/>',
    "pause": '<rect x="7" y="5" width="3.4" height="14" rx="1"/><rect x="13.6" y="5" width="3.4" height="14" rx="1"/>',
    "trash": '<path d="M3.5 6.5h17"/><path d="M9 6.5V4h6v2.5"/><path d="M18.5 6.5 17.6 20H6.4L5.5 6.5"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "bulb": '<path d="M9.5 18h5"/><path d="M10 21h4"/>'
            '<path d="M12 3a6 6 0 0 0-3.4 10.9V16h6.8v-2.1A6 6 0 0 0 12 3z"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3.2 2"/>',
    "alert": '<path d="M12 3 2.5 20h19z"/><path d="M12 9v4.5"/><path d="M12 17h.01"/>',
    "screen": '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M8 20.5h8"/><path d="M12 16.5v4"/>',
    "volume": '<path d="M11 5 6.5 9H3v6h3.5L11 19z"/><path d="M15.5 8.8a4.5 4.5 0 0 1 0 6.4"/>'
              '<path d="M18.3 6a8.5 8.5 0 0 1 0 12"/>',
    "mute": '<path d="M11 5 6.5 9H3v6h3.5L11 19z"/><path d="M16 9.5 21 14.5"/><path d="M21 9.5 16 14.5"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/>'
           '<path d="M9.5 2.5V6M14.5 2.5V6M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
    "record": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.4"/>',
    "balance": '<path d="M12 3.5v17"/><path d="M5 7.5h14"/><path d="M7.5 7.5 4 15h7z"/><path d="M16.5 7.5 13 15h7z"/>',
    "wave": '<path d="M3 12h2.5l2-5 3 10 2.5-7 2 4H21"/>',
}


def svg_icon(name: str, size: int = 16, color: str = "#cbb6ff", stroke: float = 1.9) -> str:
    """返回内联 SVG 图标，用于 HTML 片段中替代 emoji 图标。"""
    body = ICONS.get(name, ICONS["record"])
    return (
        f'<svg class="ktv-i" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round" '
        f'aria-hidden="true">{body}</svg>'
    )


def _crowd_person(cx: float, base_y: float, scale: float) -> str:
    """单个观众剪影：头 + 肩 + 举起的双臂 + 手。"""
    s = scale
    head_y = base_y - 62 * s
    shoulder_y = base_y - 44 * s
    body_h = base_y + 60 - shoulder_y
    return (
        f'<circle cx="{cx:.1f}" cy="{head_y:.1f}" r="{11 * s:.1f}"/>'
        f'<path d="M{cx - 13 * s:.1f} {shoulder_y + 8 * s:.1f} '
        f'L{cx - 31 * s:.1f} {shoulder_y - 26 * s:.1f}" stroke-width="{7 * s:.1f}"/>'
        f'<path d="M{cx + 13 * s:.1f} {shoulder_y + 8 * s:.1f} '
        f'L{cx + 31 * s:.1f} {shoulder_y - 26 * s:.1f}" stroke-width="{7 * s:.1f}"/>'
        f'<circle cx="{cx - 32 * s:.1f}" cy="{shoulder_y - 29 * s:.1f}" r="{5.2 * s:.1f}"/>'
        f'<circle cx="{cx + 32 * s:.1f}" cy="{shoulder_y - 29 * s:.1f}" r="{5.2 * s:.1f}"/>'
        f'<rect x="{cx - 17 * s:.1f}" y="{shoulder_y:.1f}" width="{34 * s:.1f}" '
        f'height="{body_h:.1f}" rx="{12 * s:.1f}"/>'
    )


def stage_background() -> str:
    """登录页舞台背景：光束 + 光晕 + 观众剪影（纯内联 SVG）。"""
    back = "".join(
        _crowd_person(16 + i * 80 + (16 if i % 2 else 0), 508, 0.72) for i in range(12)
    )
    front = "".join(_crowd_person(28 + i * 78 + (10 if i % 3 == 0 else -6), 566, 1.0) for i in range(12))
    stars = "".join(
        f'<circle cx="{x}" cy="{y}" r="{r}"/>'
        for x, y, r in [(300, 150, 1.6), (430, 92, 1.2), (560, 186, 1.8), (700, 118, 1.3),
                        (826, 232, 1.5), (238, 244, 1.2), (648, 262, 1.1), (92, 300, 1.2)]
    )
    return (
        '<svg class="stage-svg" viewBox="0 0 900 620" preserveAspectRatio="xMidYMid slice" '
        'xmlns="http://www.w3.org/2000/svg">'
        '<defs>'
        '<linearGradient id="stgBase" x1="0" y1="0" x2=".45" y2="1">'
        '<stop offset="0" stop-color="#190a36"/><stop offset=".5" stop-color="#2b1163"/>'
        '<stop offset="1" stop-color="#100523"/></linearGradient>'
        '<linearGradient id="stgBeam" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#eaf1ff" stop-opacity=".75"/>'
        '<stop offset="1" stop-color="#cbd9ff" stop-opacity="0"/></linearGradient>'
        '<radialGradient id="stgGlow">'
        '<stop offset="0" stop-color="#f2f7ff" stop-opacity=".95"/>'
        '<stop offset=".45" stop-color="#9db9ff" stop-opacity=".3"/>'
        '<stop offset="1" stop-color="#9db9ff" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="stgPurple">'
        '<stop offset="0" stop-color="#c084fc" stop-opacity=".55"/>'
        '<stop offset="1" stop-color="#c084fc" stop-opacity="0"/></radialGradient>'
        '</defs>'
        '<rect width="900" height="620" fill="url(#stgBase)"/>'
        '<circle cx="150" cy="118" r="215" fill="url(#stgGlow)"/>'
        '<circle cx="800" cy="150" r="200" fill="url(#stgPurple)"/>'
        '<g opacity=".5">'
        '<polygon points="150,118 -70,620 150,620" fill="url(#stgBeam)"/>'
        '<polygon points="150,118 110,620 360,620" fill="url(#stgBeam)"/>'
        '<polygon points="150,118 410,620 640,620" fill="url(#stgBeam)" opacity=".7"/>'
        '<polygon points="150,118 690,620 900,620" fill="url(#stgBeam)" opacity=".45"/>'
        '</g>'
        f'<g fill="rgba(255,255,255,.55)">{stars}</g>'
        f'<g fill="#150c30" stroke="#150c30" stroke-linecap="round">{back}</g>'
        f'<g fill="#07020f" stroke="#07020f" stroke-linecap="round">{front}</g>'
        '</svg>'
    )


# ===================================================================== 基础配置

_ICON_FILE = Path(__file__).resolve().parent / "assets" / "ktv_icon.png"

st.set_page_config(
    page_title="K歌助手 · KTV Agent",
    page_icon=str(_ICON_FILE) if _ICON_FILE.exists() else None,
    layout="wide",
    initial_sidebar_state="expanded",
)

KTV_CSS = """
<style>
/* === 全局背景 === */
.stApp {
    background: radial-gradient(1200px 600px at 15% -10%, rgba(138,43,226,.25), transparent 60%),
                radial-gradient(900px 500px at 95% 10%, rgba(255,0,128,.18), transparent 55%),
                radial-gradient(700px 700px at 50% 120%, rgba(75,0,130,.4), transparent 55%),
                linear-gradient(180deg, #0b0719 0%, #140829 50%, #0b0719 100%) !important;
    color: #f2efff !important;
}
.stAppViewBlockContainer { padding-top: 1.2rem; }

/* === Sidebar === */
[data-testid="stSidebar"] {
    background: rgba(12,6,30,.85) !important;
    backdrop-filter: blur(12px);
    border-right: 1px solid rgba(180,120,255,.25);
    color: #f2efff !important;
}
[data-testid="stSidebar"] * { color: #e9e4ff !important; }
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] .stMarkdown,
[data-testid="stSidebar"] span { color: #d8cfff !important; }

/* === 卡片 === */
.ktv-card {
    background: rgba(255,255,255,.07);
    border: 1px solid rgba(180,120,255,.25);
    border-radius: 14px;
    padding: 1.1rem 1.2rem;
    backdrop-filter: blur(8px);
    margin-bottom: .7rem;
}
.ktv-card-solid {
    background: rgba(32,16,60,.85);
    border: 1px solid rgba(180,120,255,.3);
    border-radius: 14px;
    padding: 1rem 1.2rem;
}

/* === 标题 === */
.ktv-hero {
    font-size: 2.6rem;
    font-weight: 800;
    background: linear-gradient(90deg,#d94eff 0%,#ff6ec4 50%,#7873f5 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
    letter-spacing: .5px;
    margin-bottom: .3rem;
}
.ktv-hero-sub { color: #bfb0ff; font-size: .95rem; margin-bottom: 1.5rem; }
.ktv-h2 {
    font-size: 1.25rem; font-weight: 700; color: #f2efff;
    border-left: 3px solid #d94eff; padding-left: .6rem; margin-bottom: .9rem;
}
.ktv-meta { color: #a495e0; font-size: .82rem; }
.ktv-sub { color: #b0a3e8; font-size: .88rem; }
.ktv-badge {
    display: inline-block; padding: .12rem .6rem; border-radius: 999px;
    font-size: .74rem; border: 1px solid rgba(180,120,255,.35);
    background: rgba(138,43,226,.25); color: #e0d1ff; margin-left: .4rem;
}
.ktv-badge-on { background: rgba(34,197,94,.25); border-color: rgba(34,197,94,.5); color: #bbf7d0; }
.ktv-badge-off { background: rgba(239,68,68,.2); border-color: rgba(239,68,68,.4); color: #fecaca; }

/* === 大卡片 / 轮麦大屏 === */
.ktv-next-hero {
    background: linear-gradient(135deg, rgba(217,78,255,.25), rgba(120,115,245,.18));
    border: 1px solid rgba(217,78,255,.45);
    border-radius: 18px;
    padding: 1.6rem 1.8rem;
}
.ktv-next-name {
    font-size: 3.4rem; font-weight: 900;
    background: linear-gradient(90deg,#d94eff,#ff6ec4);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    letter-spacing: 2px;
}
.ktv-sub-rank { font-size: 1.6rem; color: #bfb0ff; font-weight: 600; }
.ktv-rank-row {
    display: flex; align-items: center; gap: .9rem;
    padding: .5rem .9rem; border-radius: 10px;
    background: rgba(255,255,255,.05); margin-bottom: .4rem;
}
.ktv-rank-num { font-size: 1.2rem; font-weight: 800; color: #d94eff; width: 2rem; text-align: right; }

/* === 登录卡片 === */
.ktv-login-card {
    background: rgba(255,255,255,.97); border-radius: 20px;
    padding: 2rem 2.2rem; max-width: 420px;
    box-shadow: 0 24px 60px rgba(120,30,200,.5);
}
.ktv-login-title { font-size: 1.8rem; font-weight: 800; color: #2a1650; margin-bottom: .1rem; }
.ktv-login-sub { color: #6a5a9a; font-size: .9rem; margin-bottom: 1.4rem; }

/* === 按钮 === */
.stButton > button, .stForm [data-testid="stFormSubmitButton"] > button {
    background: linear-gradient(90deg,#8a2be2,#d94eff) !important;
    color: white !important; border: none !important;
    border-radius: 10px !important; padding: .55rem 1.2rem !important;
    font-weight: 600 !important;
    box-shadow: 0 6px 20px rgba(138,43,226,.45) !important;
    transition: all .2s !important;
}
.stButton > button:hover, .stForm [data-testid="stFormSubmitButton"] > button:hover {
    transform: translateY(-2px); box-shadow: 0 10px 28px rgba(217,78,255,.55) !important;
}

/* === Tabs === */
.stTabs [data-baseweb="tab-list"] {
    gap: 4px; border-bottom: 1px solid rgba(180,120,255,.3);
}
.stTabs [data-baseweb="tab"] {
    color: #c9bbe8 !important; font-weight: 500 !important;
    padding: .4rem 1rem !important; border-radius: 10px 10px 0 0 !important;
}
.stTabs [aria-selected="true"] {
    color: white !important; background: rgba(217,78,255,.3) !important;
}

/* === Chat bubbles === */
.stChatMessage {
    background: rgba(255,255,255,.06) !important;
    border: 1px solid rgba(180,120,255,.2) !important;
    border-radius: 12px !important;
}

/* === 步骤日志 === */
.ktv-step {
    border-left: 2px solid rgba(217,78,255,.5);
    padding: .4rem .8rem; margin-bottom: .4rem;
    font-size: .82rem; color: #c9bbe8;
    background: rgba(255,255,255,.04); border-radius: 8px;
}

/* === 设备卡 === */
.ktv-device {
    background: rgba(255,255,255,.05); border: 1px solid rgba(180,120,255,.25);
    border-radius: 12px; padding: .9rem 1rem; margin-bottom: .5rem;
}
.ktv-device-title { font-weight: 600; color: #f2efff; margin-bottom: .4rem; }
.ktv-device-state { font-size: .95rem; color: #d94eff; font-weight: 500; }

/* === 表格 === */
.stDataFrame { background: rgba(255,255,255,.04) !important; border-radius: 10px !important; }
.stDataFrame table { background: transparent !important; }

/* === 隐藏 streamlit 默认一些丑东西 === */
.stApp [data-testid="stToolbar"] { display: none; }
.stApp [data-testid="stHeader"] { background: transparent !important; }
#MainMenu, footer { visibility: hidden; }

/* === 内联 SVG 图标 === */
.ktv-i { vertical-align: -3px; margin-right: .45rem; flex: none; }
/* 状态圆点（替代 emoji 圆点） */
.ktv-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: .4rem; vertical-align: 1px; }
.ktv-dot-on { background: #22c55e; box-shadow: 0 0 8px rgba(34,197,94,.7); }
.ktv-dot-off { background: #6b6478; }

/* === 登录页专用 === */
.login-hero {
    position: relative;
    min-height: 596px;
    border-radius: 22px;
    overflow: hidden;
    border: 1px solid rgba(150,110,240,.22);
    box-shadow: 0 26px 70px rgba(6,2,20,.55);
}
.login-hero .stage-svg { position: absolute; inset: 0; width: 100%; height: 100%; }
.login-hero-copy {
    position: relative; z-index: 3;
    height: 100%; min-height: 596px;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center; padding: 2.4rem 2rem 3rem;
}
.login-title {
    font-size: 2.5rem; font-weight: 800; color: #ffffff; line-height: 1.25;
    letter-spacing: 1px; margin: 0 0 .7rem;
    text-shadow: 0 6px 34px rgba(120,90,255,.55), 0 1px 2px rgba(0,0,0,.4);
}
.login-subtitle { color: rgba(228,220,255,.82); font-size: 1rem; letter-spacing: 1.2px; margin: 0; }
.login-pill {
    position: absolute; top: 18px; left: 20px; z-index: 4;
    display: inline-flex; align-items: center; gap: 8px;
    padding: .32rem .95rem .32rem .38rem; border-radius: 999px;
    background: linear-gradient(90deg, rgba(139,92,246,.95), rgba(168,85,247,.85));
    color: #fff; font-size: .78rem; letter-spacing: .6px; font-weight: 500;
    box-shadow: 0 8px 22px rgba(124,58,237,.45);
}
.login-pill-num {
    width: 20px; height: 20px; border-radius: 50%;
    background: rgba(255,255,255,.24);
    display: inline-flex; align-items: center; justify-content: center;
    font-size: .72rem; font-weight: 700;
}

/* 登录卡片：真实容器（st.container key=login_card），不是裸 div */
.st-key-login_card {
    background: linear-gradient(165deg, rgba(90,54,164,.72) 0%, rgba(54,27,110,.82) 100%);
    border: 1px solid rgba(186,156,255,.26);
    border-radius: 22px;
    padding: 1.9rem 1.6rem 1.5rem;
    backdrop-filter: blur(16px);
    box-shadow: 0 26px 70px rgba(8,2,24,.6), inset 0 1px 0 rgba(255,255,255,.08);
}
.login-avatar {
    width: 78px; height: 78px; border-radius: 50%;
    margin: 0 auto 1.3rem;
    display: flex; align-items: center; justify-content: center;
    background: radial-gradient(circle at 34% 28%, #cfdcff 0%, #8b9cf5 48%, #5a49b8 100%);
    box-shadow: 0 12px 32px rgba(96,116,255,.45), inset 0 2px 6px rgba(255,255,255,.5);
}
.st-key-login_card [data-testid="stTextInput"] input {
    background: rgba(255,255,255,.07) !important;
    border: 1px solid rgba(190,160,255,.24) !important;
    color: #f5f1ff !important;
    border-radius: 10px !important;
    font-size: .92rem !important;
}
.st-key-login_card [data-testid="stTextInput"] input::placeholder { color: rgba(214,204,246,.55) !important; }
.st-key-login_card [data-testid="stButton"] button[kind="primary"] {
    background: linear-gradient(90deg, #7c3aed 0%, #a855f7 100%) !important;
    border: none !important;
    border-radius: 10px !important;
    font-weight: 600;
    letter-spacing: 2px;
    box-shadow: 0 10px 26px rgba(139,92,246,.45);
}
.st-key-login_card [role="radiogroup"] { justify-content: center; gap: 1.2rem; }
.room-badge {
    background: rgba(255,255,255,.07);
    border: 1px dashed rgba(190,160,255,.45);
    border-radius: 10px; padding: .6rem 1rem; text-align: center;
    font-size: 1.45rem; font-weight: 800; color: #e8dcff; letter-spacing: 4px;
    margin-bottom: .6rem; font-family: 'Courier New', monospace;
}
.room-badge-label { font-size: .74rem; color: rgba(212,200,246,.7); margin-bottom: .3rem; letter-spacing: 1px; }
.login-note { font-size: .76rem; color: rgba(206,194,240,.6); margin-top: .6rem; }
</style>
"""
st.markdown(KTV_CSS, unsafe_allow_html=True)

# ===================================================================== 初始化

@st.cache_resource
def _boot() -> dict:
    """建库 + 导入曲库 + 写入演示场景 + 启动守护线程。"""
    result = bootstrap(demo=True)
    init_room_devices(1)
    start_alarm_daemon()
    return result


_boot()

# ===================================================================== 会话状态

if "authed" not in st.session_state:
    st.session_state.authed = False
if "room_id" not in st.session_state:
    st.session_state.room_id = 1
if "current_user" not in st.session_state:
    st.session_state.current_user = ""
if "messages" not in st.session_state:
    st.session_state.messages = []
if "service" not in st.session_state:
    st.session_state.service = None

# ===================================================================== 登录 / 进入系统（Tab 0）

if not st.session_state.authed:
    # 初始化开房间用的临时房号
    if "temp_room_id" not in st.session_state:
        st.session_state.temp_room_id = random.randint(100000, 999999)
    if "login_mode" not in st.session_state:
        st.session_state.login_mode = "create"  # create | join

    # —— 舞台 Hero + 右侧玻璃登录卡片 ——
    left_col, right_col = st.columns([1.55, 1], gap="large", vertical_alignment="center")

    # 左侧：舞台光束 + 观众剪影 + 标题
    with left_col:
        st.markdown(
            '<div class="login-hero">'
            '<div class="login-pill"><span class="login-pill-num">1</span>登录 / 进入系统</div>'
            + stage_background()
            + '<div class="login-hero-copy">'
            '<div class="login-title">KTV 智能点歌 Agent</div>'
            '<div class="login-subtitle">让音乐更简单，让聚会更有趣</div>'
            '</div></div>',
            unsafe_allow_html=True,
        )

    # 右侧：登录卡片（真实容器，避免出现空白白框）
    with right_col:
        card = st.container(key="login_card")
        with card:
            st.markdown(
                f'<div class="login-avatar">{svg_icon("user", 34, "#ffffff", 2.0)}</div>',
                unsafe_allow_html=True,
            )

            # 模式切换（开房间 / 加入房间）
            mode = st.radio(
                "选择模式",
                ["create", "join"],
                format_func=lambda x: "开房间" if x == "create" else "加入房间",
                horizontal=True,
                label_visibility="collapsed",
                key="login_mode",
            )

            nickname = st.text_input(
                "昵称（必填）",
                placeholder="请输入昵称（中文 / 英文 / 下划线）",
                label_visibility="collapsed",
                key="login_nickname",
            )

            if mode == "create":
                # 开房间：自动生成房号 + 可刷新
                st.markdown(
                    f'<div class="room-badge-label">{svg_icon("home", 13)}您的房间号</div>'
                    f'<div class="room-badge">{st.session_state.temp_room_id}</div>',
                    unsafe_allow_html=True,
                )
                if st.button("换一个房号", icon=":material/refresh:", key="regen_room",
                             use_container_width=True):
                    st.session_state.temp_room_id = random.randint(100000, 999999)
                    st.rerun()
                room_input_val = str(st.session_state.temp_room_id)
            else:
                # 加入房间：手填房号
                room_input_val = st.text_input(
                    "房间号（必填）",
                    placeholder="请输入 6 位房间号",
                    label_visibility="collapsed",
                    key="login_room_input",
                )

            # 提交按钮
            submitted = st.button(
                "进入房间",
                icon=":material/login:",
                use_container_width=True,
                type="primary",
                key="login_submit",
            )

            if submitted:
                nickname = (nickname or "").strip()
                # 昵称校验：必填 + 中文/英文/下划线 + 长度
                if not nickname:
                    st.error("请输入昵称", icon=":material/error:")
                elif not re.match(r'^[\u4e00-\u9fa5A-Za-z_]+$', nickname):
                    st.error("昵称只能包含中文、英文和下划线", icon=":material/error:")
                elif len(nickname) > 16:
                    st.error("昵称不能超过 16 个字符", icon=":material/error:")
                else:
                    rid = None
                    if mode == "create":
                        rid = st.session_state.temp_room_id
                    else:
                        room_input_val = (room_input_val or "").strip()
                        if not room_input_val:
                            st.error("请输入房间号", icon=":material/error:")
                        elif not room_input_val.isdigit() or len(room_input_val) != 6:
                            st.error("房间号必须是 6 位数字", icon=":material/error:")
                        else:
                            rid = int(room_input_val)

                    if rid is not None:
                        room = get_room(rid)
                        if not room:
                            ensure_room("自定义包厢", room_id=rid)
                        ensure_user(rid, nickname)
                        st.session_state.room_id = rid
                        st.session_state.current_user = nickname
                        st.session_state.authed = True
                        st.rerun()

            st.markdown(
                f'<div class="login-note">{svg_icon("bulb", 12)}'
                '不使用真实歌曲音频，仅演示智能点歌与公平轮麦</div>',
                unsafe_allow_html=True,
            )

    st.stop()

# ===================================================================== Sidebar

with st.sidebar:
    st.markdown(
        f'<div class="ktv-h2" style="margin-bottom:.35rem;">'
        f'{svg_icon("mic", 20, "#e6d7ff", 2.0)}K歌助手</div>',
        unsafe_allow_html=True,
    )
    cfg = get_llm_config()
    dot_cls = "ktv-dot-on" if cfg["api_key"] else "ktv-dot-off"
    mode_text = html.escape(cfg["model_id"]) if cfg["api_key"] else "关键词规则"
    mode_name = "LLM 模式" if cfg["api_key"] else "离线规则模式"
    st.markdown(
        f'<div class="ktv-meta"><span class="ktv-dot {dot_cls}"></span>{mode_name} · {mode_text}</div>',
        unsafe_allow_html=True,
    )
    st.divider()

    # 房间与成员
    users = list_users(st.session_state.room_id)
    if users:
        active_names = [u["name"] for u in users if u["status"] == "active"]
        st.markdown(f"**房间 {st.session_state.room_id}**  ·  {len(active_names)} 人在线")
        idx = active_names.index(st.session_state.current_user) if st.session_state.current_user in active_names else 0
        st.session_state.current_user = st.selectbox(
            "当前点歌人", active_names, index=idx, label_visibility="collapsed"
        )
    else:
        st.session_state.current_user = st.text_input("你的昵称", value=st.session_state.current_user or "张三")
        if st.button("加入房间", icon=":material/login:", width="stretch"):
            ensure_user(st.session_state.room_id, st.session_state.current_user)
            st.rerun()

    with st.expander("成员管理", expanded=False, icon=":material/group:"):
        for u in users:
            dot_cls = "ktv-dot-off" if u["status"] == "left" else "ktv-dot-on"
            col_n, col_l = st.columns([3, 1])
            col_n.markdown(
                f'<span class="ktv-dot {dot_cls}"></span>{html.escape(u["name"])}',
                unsafe_allow_html=True,
            )
            if col_l.button("离", key=f"leave_{u['id']}"):
                set_user_status(st.session_state.room_id, u["name"], "left")
                st.rerun()
        new_name = st.text_input("加入新成员", key="new_member", placeholder="昵称")
        if st.button("加入 →", width="stretch") and new_name.strip():
            ensure_user(st.session_state.room_id, new_name.strip())
            st.rerun()

    st.divider()
    c1, c2 = st.columns(2)
    if c1.button("清空对话", icon=":material/cleaning_services:", width="stretch"):
        st.session_state.messages = []
        st.session_state.service = None
        st.rerun()
    if c2.button("重置数据", icon=":material/restart_alt:", width="stretch"):
        reset_db(demo=True)
        init_room_devices(st.session_state.room_id)
        st.session_state.messages = []
        st.session_state.service = None
        st.rerun()
    if st.button("退出登录", icon=":material/logout:", width="stretch"):
        st.session_state.authed = False
        st.session_state.messages = []
        st.session_state.current_user = ""
        st.rerun()

    # CPS 快捷控制
    st.divider()
    st.markdown(
        f'<div class="ktv-h2" style="font-size:1rem;">{svg_icon("bolt")}CPS 快捷控制</div>',
        unsafe_allow_html=True,
    )

    # API 配置面板
    with st.expander("LLM 模式配置", expanded=False, icon=":material/key:"):
        current = get_llm_config()
        ss_key = st.text_input("API Key", value=current["api_key"] or "", type="password",
                               placeholder="sk-... 或留空走离线规则", label_visibility="collapsed")
        ss_base = st.text_input("API Base（可选）", value=current["api_base"] or "",
                                placeholder="https://api.deepseek.com/v1  或 https://api.openai.com/v1",
                                label_visibility="collapsed")
        ss_model = st.text_input("Model", value=current["model_id"] or "gpt-4o-mini",
                                 placeholder="gpt-4o-mini / deepseek-chat / qwen-plus",
                                 label_visibility="collapsed")
        col_save, col_test = st.columns(2)
        if col_save.button("保存并切换", icon=":material/save:", width="stretch"):
            save_llm_config(ss_key, ss_base, ss_model, persist=True)
            st.session_state.service = None
            st.success("已保存，刷新即可生效")
        if col_test.button("测试连通", icon=":material/network_check:", width="stretch"):
            try:
                from agent.ktv_agent import build_agent
                agent = build_agent(st.session_state.room_id, st.session_state.current_user, max_steps=3)
                result = agent.run("你好，回复 OK")
                st.success(f"连通 OK：{result}")
            except Exception as exc:
                st.error(f"失败：{exc}")
        st.caption("• 留空 API Key 自动走离线规则模式（功能相同、速度更快、零成本）\n"
                   "• 支持任何 OpenAI 兼容服务：DeepSeek / 通义 / 千问 / vLLM / SiliconFlow\n"
                   "• 保存后写入 .env，下次启动自动加载")

    col1, col2, col3, col4 = st.columns(4)
    if col1.button("唱歌", icon=":material/mic:", help="麦克风占用"):
        for r in on_song_start(st.session_state.room_id):
            st.toast(r.get("message", str(r)))
        st.rerun()
    if col2.button("唱完", icon=":material/check:", help="麦克风释放"):
        items = list_queue(st.session_state.room_id)
        target = next((i for i in items if i["status"] == "singing"), items[0] if items else None)
        if target:
            mark_song_sung(st.session_state.room_id, queue_id=target["queue_id"])
        for r in on_song_finish(st.session_state.room_id):
            st.toast(r.get("message", str(r)))
        st.rerun()
    if col3.button("轮麦", icon=":material/swap_horiz:"):
        result = schedule_next_singer(st.session_state.room_id, apply=True)
        st.toast(result.get("message", "已调度"))
        st.rerun()
    if col4.button("告警", icon=":material/warning:"):
        for cmd in ("controller_warn", "speaker_off"):
            r = send_command(st.session_state.room_id, "", cmd)
            st.toast(r.get("message", str(r)))
        st.rerun()

# ===================================================================== 主区 Tabs

tab_lobby, tab_queue, tab_fair, tab_cps, tab_members, tab_cps_demo = st.tabs(
    [
        ":material/forum: 智能点歌大厅",
        ":material/queue_music: 点歌队列",
        ":material/balance: FairSing 公平轮麦",
        ":material/memory: CPS 设备面板",
        ":material/groups: 成员管理",
        ":material/science: CPS 闭环演示",
    ]
)

ROOM = st.session_state.room_id


# ---------------------------------------------------------------- Tab 1: 点歌大厅

def _service() -> KTVAgentService:
    svc = st.session_state.get("service")
    if svc is None or svc.room_id != ROOM or svc.current_user != st.session_state.current_user:
        svc = KTVAgentService(room_id=ROOM, current_user=st.session_state.current_user)
        st.session_state.service = svc
    return svc


with tab_lobby:
    chat_col, side_col = st.columns([2.1, 1], gap="large")

    with chat_col:
        st.markdown(
            f'<div class="ktv-card">'
            f'<div class="ktv-h2">{svg_icon("mic")}自然语言点歌</div>'
            f'<div class="ktv-sub">把你想做的事直接说给我就行，我会自主调用搜索、推荐、点歌等工具。</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        container = st.container(height=440, border=False)
        with container:
            if not st.session_state.messages:
                st.markdown(
                    f'<div class="ktv-card">'
                    f'{svg_icon("bulb")}<b>试试这样说：</b><br/>'
                    '· 帮我找三首周杰伦比较经典的歌曲<br/>'
                    '· 推荐几首适合朋友聚会的中文流行歌，加到我的点歌列表<br/>'
                    '· 查看当前点歌队列<br/>'
                    '· 帮我们安排公平的演唱顺序<br/>'
                    '· 麦克风占用了没？'
                    '</div>',
                    unsafe_allow_html=True,
                )
            for msg in st.session_state.messages:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])
                    if msg.get("mode"):
                        st.caption(f"模式：{msg['mode']}" + (f"  · {msg['error']}" if msg.get("error") else ""))
                    steps = msg.get("steps") or []
                    visible = [s for s in steps if s.get("tool_calls")]
                    if visible:
                        with st.expander(f"执行过程（{len(visible)} 步）", expanded=False,
                                         icon=":material/timeline:"):
                            for step in visible:
                                for call in step["tool_calls"]:
                                    args = call.get("arguments") or {}
                                    st.markdown(
                                        f"<div class='ktv-step'>第 {step['step']} 步 · 调用 "
                                        f"<b>{html.escape(str(call['name']))}</b><br/>"
                                        f"<span class='ktv-meta'>{html.escape(json.dumps(args, ensure_ascii=False))}</span>"
                                        f"</div>",
                                        unsafe_allow_html=True,
                                    )
                                    if step.get("observations"):
                                        st.markdown(
                                            f"<div class='ktv-step'>观察：{html.escape(step['observations'][:320])}</div>",
                                            unsafe_allow_html=True,
                                        )

        with st.form("chat", clear_on_submit=True):
            col_i, col_s = st.columns([5, 1])
            user_text = col_i.text_input(
                "输入",
                placeholder="例如：推荐三首聚会中文歌，加到我的队列",
                label_visibility="collapsed",
                key="chat_input",
            )
            submitted = col_s.form_submit_button("发送", use_container_width=True)

        if submitted and user_text.strip():
            st.session_state.messages.append({"role": "user", "content": user_text.strip()})
            with st.spinner("Agent 执行中..."):
                result = _service().chat(user_text.strip())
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

        # CPS 闭环：用户点歌时，显示屏自动切到"菜单"（感知 → 响应 示例）
        snapshot = perceive_room(ROOM)
        mic_state = "使用中" if snapshot["is_singing"] else "空闲"
        display_state = "播放中" if snapshot["is_playing"] else "待命"
        st.caption(f"CPS 感知：麦克风 {mic_state} · 显示屏 {display_state}")

    with side_col:
        st.markdown(
            f'<div class="ktv-h2">{svg_icon("target")}快捷入口</div>', unsafe_allow_html=True
        )
        quick_cols = st.columns(2)
        presets = [
            ("周杰伦", "帮我找三首周杰伦比较经典的歌曲", ":material/search:"),
            ("聚会三歌", "推荐三首适合朋友聚会的中文流行歌，加到我的队列", ":material/celebration:"),
            ("看队列", "查看当前点歌列表", ":material/format_list_bulleted:"),
            ("下一位", "帮我们四个人安排公平的演唱顺序", ":material/auto_awesome:"),
            ("占麦", "麦克风现在被占用了吗？", ":material/mic:"),
            ("唱完", "我唱完刚刚那首了，记录一下", ":material/check:"),
        ]
        for idx, (label, text, ico) in enumerate(presets):
            if quick_cols[idx % 2].button(label, icon=ico, key=f"quick_{idx}", width="stretch"):
                st.session_state.messages.append({"role": "user", "content": text})
                with st.spinner("执行中..."):
                    result = _service().chat(text)
                st.session_state.messages.append(
                    {"role": "assistant", "content": result.answer, "steps": result.steps, "mode": "快捷执行"}
                )
                st.rerun()

        st.markdown(
            f'<div class="ktv-h2" style="margin-top:1.2rem;">{svg_icon("music")}曲库概览</div>',
            unsafe_allow_html=True,
        )
        st.caption("65 首热门歌，6 类风格，覆盖华语 / 粤语 / 英文")


# ---------------------------------------------------------------- Tab 2: 点歌队列

with tab_queue:
    items = list_queue(ROOM)
    st.markdown(
        f'<div class="ktv-h2">{svg_icon("list")}当前点歌队列</div>', unsafe_allow_html=True
    )

    if not items:
        st.info("队列为空，去「智能点歌大厅」点几首歌热闹一下吧", icon=":material/library_music:")
    else:
        queue_rows = []
        for index, it in enumerate(items, 1):
            queue_rows.append(
                {
                    "#": index,
                    "状态": "演唱中" if it["status"] == "singing" else "待唱",
                    "歌曲": f"《{it['title']}》",
                    "歌手": it["artist"],
                    "点歌人": it["user_name"],
                    "语种": it["language"],
                    "难度": "★" * it["difficulty"],
                }
            )
        st.dataframe(queue_rows, use_container_width=True, hide_index=True, height=400)

        st.markdown('<div class="ktv-h2" style="margin-top:1rem;">快速操作</div>', unsafe_allow_html=True)
        for index, it in enumerate(items, 1):
            col1, col2, col3, col4 = st.columns([1.2, 3, 1.2, 1.2])
            col1.markdown(f"**#{index}**")
            col2.markdown(f"《{it['title']}》 — {it['artist']} · {it['user_name']}点")
            if col3.button("唱完", icon=":material/check:", key=f"done_q_{it['queue_id']}"):
                mark_song_sung(ROOM, queue_id=it["queue_id"])
                for r in on_song_finish(ROOM):
                    st.toast(r.get("message", str(r)))
                st.rerun()
            if col4.button("删除", icon=":material/delete:", key=f"del_q_{it['queue_id']}"):
                delete_queue_item(it["queue_id"])
                st.rerun()


# ---------------------------------------------------------------- Tab 3: FairSing 轮麦大屏

with tab_fair:
    ranked = rank_fair_order(ROOM)
    candidates = ranked["candidates"]

    if candidates:
        top = candidates[0]
        st.markdown(
            f'<div class="ktv-next-hero">'
            f'<div class="ktv-sub-rank">下一位演唱者</div>'
            f'<div class="ktv-next-name">{html.escape(top["name"])}</div>'
            f'<div class="ktv-meta">{svg_icon("chart", 13)}已唱 {top["total_sings"]} 首  ·  '
            f'{svg_icon("clock", 13)}等待 {top["wait_minutes"]} 分钟  ·  待唱 {top["pending_songs"]} 首</div>'
            f'<div class="ktv-meta" style="margin-top:.3rem;">{svg_icon("sparkle", 13)}'
            f'{html.escape(top["reason"])}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div class="ktv-next-hero" style="text-align:center;">'
            '<div class="ktv-sub-rank">暂无可用歌手</div>'
            '<div class="ktv-meta">队列为空 · 或所有人都没有待唱歌曲</div>'
            '</div>',
            unsafe_allow_html=True,
        )

    st.markdown(
        f'<div class="ktv-h2" style="margin-top:1.4rem;">{svg_icon("balance")}公平排序</div>',
        unsafe_allow_html=True,
    )

    if candidates:
        for item in candidates:
            st.markdown(
                f'<div class="ktv-rank-row">'
                f'<span class="ktv-rank-num">#{item["rank"]}</span>'
                f'<div style="flex:1;">'
                f'<b style="font-size:1.05rem;">{html.escape(item["name"])}</b>'
                f' <span class="ktv-badge">唱过 {item["total_sings"]}</span>'
                f' <span class="ktv-badge">等 {item["wait_minutes"]} 分</span>'
                f' <span class="ktv-badge">待唱 {item["pending_songs"]}</span>'
                f'</div>'
                f'<div class="ktv-meta">{html.escape(item["reason"])}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
    if ranked["skipped"]:
        st.caption(
            "已跳过：" + "、".join(f"{s['name']}（{s['reason']}）" for s in ranked["skipped"])
        )

    col_act1, col_act2, col_act3 = st.columns([1, 1, 1])
    if col_act1.button("自动安排下一位", icon=":material/auto_awesome:", width="stretch"):
        result = schedule_next_singer(ROOM, apply=True)
        if result["ok"]:
            st.toast(f"已安排：{result['next_singer']['name']}")
        else:
            st.warning(result.get("message", "无法安排"))
        st.rerun()
    if col_act2.button("看演唱统计", icon=":material/bar_chart:", width="stretch"):
        stats = get_singing_stats(ROOM)
        if stats["ok"]:
            rows = [
                {
                    "歌手": s["name"],
                    "状态": "在线" if s["status"] == "active" else "离线",
                    "已唱": s["total_sings"],
                    "等待(分)": s["wait_minutes"],
                    "待唱": s["pending_songs"],
                }
                for s in stats["singers"]
            ]
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.caption("暂无记录")
    st.caption("规则：次数最少 → 等待最久 → 本轮未唱 → user_id 兜底（稳定全序）")


# ---------------------------------------------------------------- Tab 4: CPS 设备面板

with tab_cps:
    st.markdown(
        f'<div class="ktv-h2">{svg_icon("bolt")}CPS 虚拟设备面板</div>', unsafe_allow_html=True
    )
    st.caption("软件仿真的物理层，展示「感知 → 分析 → 控制 → 反馈」闭环中的设备状态。可手动测试指令。")

    devices = read_all(ROOM)

    def state_badge(state: str) -> str:
        on_list = ("idle", "online", "playing", "normal")
        cls = "ktv-badge-on" if state in on_list else "ktv-badge-off"
        return f'<span class="ktv-badge {cls}">{state}</span>'

    for dev in devices:
        label = DEVICE_LABELS.get(dev["device_type"], dev["device_type"])
        st.markdown(
            f'<div class="ktv-device">'
            f'<div class="ktv-device-title">{label}  <span class="ktv-badge">{dev["device_id"]}</span> {state_badge(dev["state"])}</div>'
            f'<div class="ktv-meta">最近更新：{dev["updated_at"] or "-"}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        col_a, col_b, col_c = st.columns(3)
        if dev["device_type"] == "microphone":
            if col_a.button("释放 mic", key=f"mic_idle_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "mic_idle")["message"])
            if col_b.button("占用 mic", key=f"mic_use_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "mic_use")["message"])
            if col_c.button("静音 mic", key=f"mic_mute_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "mic_mute")["message"])
        elif dev["device_type"] == "speaker":
            if col_a.button("开", icon=":material/volume_up:", key=f"sp_on_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "speaker_on")["message"])
            if col_b.button("关", icon=":material/volume_off:", key=f"sp_off_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "speaker_off")["message"])
            if col_c.button("静音", icon=":material/volume_mute:", key=f"sp_mute_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "speaker_mute")["message"])
        elif dev["device_type"] == "display":
            if col_a.button("播放", icon=":material/play_arrow:", key=f"d_play_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "display_play")["message"])
            if col_b.button("待命", icon=":material/pause:", key=f"d_sb_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "display_standby")["message"])
            if col_c.button("菜单", icon=":material/tv:", key=f"d_m_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "display_menu")["message"])
        elif dev["device_type"] == "room_controller":
            if col_a.button("正常", icon=":material/check_circle:", key=f"c_ok_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "controller_reset")["message"])
            if col_b.button("告警", icon=":material/warning:", key=f"c_w_{dev['device_id']}", width="stretch"):
                st.toast(send_command(ROOM, dev["device_id"], "controller_warn")["message"])

    st.markdown(
        f'<div class="ktv-h2" style="margin-top:1.2rem;">{svg_icon("clock")}事件流（最近 20 条）</div>',
        unsafe_allow_html=True,
    )
    events = list_events(ROOM, 20)
    if events:
        st.dataframe(
            [
                {
                    "时间": e["at"],
                    "设备": e["device_id"],
                    "指令": e["command"],
                    "变化": f"{e['before']} → {e['after']}",
                }
                for e in events
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption("还没有控制事件")


# ---------------------------------------------------------------- Tab 5: 成员管理

with tab_members:
    st.markdown(f'<div class="ktv-h2">{svg_icon("users")}房间成员</div>', unsafe_allow_html=True)
    stats = get_singing_stats(ROOM)
    if stats["ok"]:
        rows = [
            {
                "昵称": s["name"],
                "状态": "在房" if s["status"] == "active" else "已离场",
                "已唱": s["total_sings"],
                "等待(分)": s["wait_minutes"],
                "待唱": s["pending_songs"],
                "身份": "当前点歌人" if s["name"] == st.session_state.current_user else "",
            }
            for s in stats["singers"]
        ]
        st.dataframe(rows, use_container_width=True, hide_index=True, height=260)
    else:
        st.caption("暂无成员")

    st.markdown(
        f'<div class="ktv-h2" style="margin-top:1rem;">{svg_icon("clock")}演唱历史</div>',
        unsafe_allow_html=True,
    )
    records = list_records(ROOM)
    if records:
        st.dataframe(
            [
                {"时间": r["sung_at"], "歌手": r["user_name"], "歌曲": f"《{r['title']}》", "轮次": r["round_no"]}
                for r in records
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption("暂无演唱记录")


# ---------------------------------------------------------------- Tab 6: CPS 闭环演示

with tab_cps_demo:
    st.markdown(f'<div class="ktv-h2">{svg_icon("flask")}CPS 闭环演示</div>', unsafe_allow_html=True)
    st.caption("这是课程要求的 CPS 基础功能：多用户请求并发处理 + 优先级仲裁 + 上下文切换日志。")

    st.markdown("**并发输入框**（每行一条，格式「昵称：内容」）")
    default = (
        "张三：帮我找三首周杰伦的歌\n"
        "李四：先切歌，紧急！\n"
        "王五：帮我们安排公平的演唱顺序\n"
        "赵六：看看现在队列里有什么"
    )
    raw = st.text_area("请求列表", value=default, height=140, label_visibility="collapsed")

    if st.button("并发处理这些请求", icon=":material/bolt:", width="stretch"):
        pairs = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            if "：" in line:
                u, t = line.split("：", 1)
            elif ":" in line:
                u, t = line.split(":", 1)
            else:
                u, t = st.session_state.current_user or "访客", line
            pairs.append((u.strip(), t.strip()))

        requests = make_requests(pairs)
        scheduler = CPSScheduler(concurrency=1)

        async def handler(req):
            from agent.offline_agent import OfflineAgent
            agent = OfflineAgent(ROOM, req.user_name)
            result = agent.run(req.text)
            return {"request_id": req.request_id, "user_name": req.user_name, "priority": req.priority_label, "answer": result["answer"]}

        output = scheduler.run_sync(requests, handler)

        st.markdown("**派发顺序（按优先级 → 到达顺序排序）**")
        st.dataframe(
            [{"请求": r["request_id"], "用户": r["user_name"], "优先级": r["priority"]} for r in requests],
            use_container_width=True, hide_index=True,
        )
        st.markdown("**实际执行顺序：** " + " → ".join(output["dispatch_order"]))

        st.markdown("**切换日志（switch_log）**")
        st.dataframe(output["switch_log"], use_container_width=True, hide_index=True, height=220)

        st.markdown("**结果**")
        for item in output["results"]:
            st.markdown(f"- **{item['request_id']} · {item['user_name']}**")
            st.caption(item.get("answer") or item.get("error", ""))
