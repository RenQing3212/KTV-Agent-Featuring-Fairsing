"""K歌助手 · KTV Agent —— 产品级界面。

多页面 Tab 结构 + 紫/深紫 KTV 风格 + CPS 物理仿真联动。
"""

from __future__ import annotations

import base64
import html
import json
import random
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import streamlit as st

from agent.cps import CPSScheduler, make_requests
from agent.ktv_agent import KTVAgentService, get_llm_config, save_llm_config
from cps import (
    DEVICE_LABELS,
    get_driver,
    health_check,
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
    list_room_events,
    list_users,
    log_event,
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
    "dice": '<rect x="3.5" y="3.5" width="17" height="17" rx="4"/>'
            '<circle cx="8.5" cy="8.5" r="1.1"/><circle cx="15.5" cy="8.5" r="1.1"/>'
            '<circle cx="12" cy="12" r="1.1"/><circle cx="8.5" cy="15.5" r="1.1"/>'
            '<circle cx="15.5" cy="15.5" r="1.1"/>',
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


# ===================================================================== 基础配置

_ICON_FILE = Path(__file__).resolve().parent / "assets" / "ktv_icon.png"
_LOGIN_BG = Path(__file__).resolve().parent / "assets" / "login_bg.jpg"
_BG_CACHE: str | None = None


def login_bg_url() -> str:
    """登录页背景（舞台霓虹光斑图）内联为 data URI，避免额外静态路由。"""
    global _BG_CACHE
    if _BG_CACHE is None:
        _BG_CACHE = base64.b64encode(_LOGIN_BG.read_bytes()).decode("ascii")
    return f"url('data:image/jpeg;base64,{_BG_CACHE}')"


_STAGE_CACHE: str | None = None

# 观众剪影：确定性高度表（避免每次重绘随机）
_CROWD_BACK = [92, 74, 104, 84, 96, 70, 108, 88, 78, 100, 86, 94, 72, 106, 82, 98,
               76, 102, 90, 80, 96, 74, 104, 88, 84, 98, 78, 94, 86, 106, 72, 100,
               90, 82, 96, 76, 104, 88, 80, 100]
_CROWD_FRONT = [118, 96, 132, 108, 124, 92, 140, 114, 100, 128, 110, 120, 94, 136,
                104, 126, 98, 132, 116, 106, 124, 96, 138, 112, 108, 126, 100, 120,
                110, 134, 94, 128, 116, 104, 124, 98, 132, 112, 106, 126]


def stage_svg() -> str:
    """演唱会舞台场景：顶光光柱 + 地灯 + 两层观众剪影 + 漂浮音符（静态 SVG）。"""
    parts: list[str] = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1440 900" '
        'preserveAspectRatio="xMidYMax slice">',
        '<defs><filter id="soft" x="-40%" y="-40%" width="180%" height="180%">'
        '<feGaussianBlur stdDeviation="15"/></filter></defs>',
        # 舞台地灯 + 观众席背光
        '<ellipse cx="720" cy="890" rx="680" ry="120" fill="#6d4bff" opacity=".22" filter="url(#soft)"/>',
        '<ellipse cx="720" cy="770" rx="720" ry="66" fill="#7c5cff" opacity=".16" filter="url(#soft)"/>',
    ]

    # 顶光光柱（交错、窄一些，读得出是舞台灯）
    beams = [(360, 190, "#a855f7", .26), (540, 420, "#38bdf8", .22),
             (700, 700, "#a855f7", .16), (900, 1060, "#38bdf8", .22),
             (1100, 1290, "#a855f7", .18)]
    parts.append('<g filter="url(#soft)">')
    for x0, x1, color, op in beams:
        parts.append(
            f'<polygon points="{x0},0 {x1},900 {x1 + 96},900 {x0 + 58},0" '
            f'fill="{color}" opacity="{op}"/>'
        )
    parts.append("</g>")

    # 后排观众（稍亮，形成景深）
    x, i = -14, 0
    while x < 1460:
        h = int(_CROWD_BACK[i % len(_CROWD_BACK)] * 1.16)
        parts.append(f'<rect x="{x - 23}" y="{900 - h}" width="46" height="{h + 26}" rx="15" fill="#1c1138"/>')
        parts.append(f'<circle cx="{x}" cy="{900 - h - 5}" r="11.5" fill="#1c1138"/>')
        x += 36
        i += 1

    # 前排观众（更暗，举起手臂）
    x, i = 10, 0
    while x < 1460:
        h = int(_CROWD_FRONT[i % len(_CROWD_FRONT)] * 1.16)
        parts.append(f'<rect x="{x - 25}" y="{900 - h}" width="50" height="{h + 26}" rx="16" fill="#07030d"/>')
        parts.append(f'<circle cx="{x}" cy="{900 - h - 6}" r="12.5" fill="#07030d"/>')
        if i % 3 == 0:
            sy = 900 - h + 24
            parts.append(
                f'<rect x="{x - 27}" y="{sy - 70}" width="9" height="74" rx="4.5" '
                f'fill="#07030d" transform="rotate(-26 {x - 27} {sy})"/>'
            )
            parts.append(
                f'<rect x="{x + 18}" y="{sy - 66}" width="9" height="70" rx="4.5" '
                f'fill="#07030d" transform="rotate(24 {x + 18} {sy})"/>'
            )
        x += 44
        i += 1

    # 漂浮音符（避开右侧卡片区域）
    for nx, ny, sc, color, op in [
        (118, 636, 2.6, "#9db4ff", .40), (300, 286, 1.7, "#7fa6ff", .34),
        (470, 502, 1.3, "#a9b8ff", .30), (690, 716, 2.1, "#a9b8ff", .34),
        (862, 198, 1.4, "#8fd0ff", .28),
    ]:
        parts.append(
            f'<g transform="translate({nx},{ny}) scale({sc})" fill="none" stroke="{color}" '
            f'stroke-width="1.9" stroke-linecap="round" opacity="{op}">{ICONS["music"]}</g>'
        )

    parts.append("</svg>")
    return "".join(parts)


def stage_css_url() -> str:
    """舞台场景内联为 CSS data URI。"""
    global _STAGE_CACHE
    if _STAGE_CACHE is None:
        _STAGE_CACHE = quote(stage_svg(), safe="")
    return f'url("data:image/svg+xml,{_STAGE_CACHE}")'


st.set_page_config(
    page_title="K歌助手 · KTV Agent",
    page_icon=str(_ICON_FILE) if _ICON_FILE.exists() else None,
    layout="wide",
    initial_sidebar_state="collapsed",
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

/* === 登录页：霓虹赛博舞台 === */
:root { --ktv-violet: #a855f7; --ktv-blue: #38bdf8; }

.st-key-login_hero { padding: 1rem 1.2rem 1rem 1.9rem; }
.ktv-login-hero {
    position: relative; min-height: 430px;
    display: flex; flex-direction: column; justify-content: center;
}

/* 舞台顶光（两束，弱化不刺眼） */
.login-spot {
    position: absolute; inset: -8% -6% auto -6%; height: 82%;
    background:
        radial-gradient(58% 92% at 20% 0%, rgba(168,85,247,.22), transparent 62%),
        radial-gradient(54% 86% at 78% 0%, rgba(56,189,248,.18), transparent 60%);
    filter: blur(8px); pointer-events: none;
}

/* 霓虹椭圆环（呼应参考图标题外圈） */
.login-hero-ring {
    position: absolute; left: -3%; top: 13%; width: 100%; height: 64%;
    border: 1px solid rgba(160,170,255,.18);
    border-radius: 50%;
    box-shadow: 0 0 70px rgba(120,110,255,.15), inset 0 0 90px rgba(110,110,255,.07);
    pointer-events: none;
}

/* 顶部小标 */
.login-kicker {
    position: relative; z-index: 1;
    display: inline-flex; align-items: center; gap: .6rem;
    font-size: .68rem; letter-spacing: .42em; text-transform: uppercase;
    color: rgba(196,203,255,.55); margin-bottom: 1.15rem;
}
.login-kicker .dot {
    width: 6px; height: 6px; border-radius: 50%;
    background: var(--ktv-blue); box-shadow: 0 0 10px rgba(56,189,248,.9);
}

/* 双行标题：实心白 + 描边空心 */
.login-title { position: relative; z-index: 1; display: flex; flex-direction: column; margin: 0 0 1.25rem; }
.login-title .t1 {
    font-size: clamp(1.85rem, 2.9vw, 2.7rem); font-weight: 900; letter-spacing: .16em;
    color: #ffffff; line-height: 1.18;
    text-shadow: 0 0 20px rgba(168,85,247,.45), 0 0 64px rgba(56,189,248,.22);
}
.login-title .t2 {
    font-size: clamp(2.5rem, 4.2vw, 3.9rem); font-weight: 900; letter-spacing: .12em;
    line-height: 1.06; color: transparent;
    -webkit-text-stroke: 1.3px rgba(198,214,255,.80);
    text-shadow: 0 0 30px rgba(56,189,248,.28);
}

.login-subtitle {
    position: relative; z-index: 1;
    display: flex; align-items: center; gap: .9rem;
    color: rgba(214,210,248,.78); font-size: .95rem; letter-spacing: .2em;
}
.login-subtitle .dash { flex: 0 0 52px; height: 1px; background: linear-gradient(90deg, transparent, rgba(160,175,255,.65)); }
.login-subtitle .dash.r { background: linear-gradient(90deg, rgba(160,175,255,.65), transparent); }

/* === 毛玻璃登录卡片 === */
.st-key-login_card {
    position: relative;
    background: linear-gradient(168deg, rgba(30,24,66,.62) 0%, rgba(16,12,38,.58) 100%);
    border-radius: 20px;
    padding: 1.9rem 1.8rem 1.4rem;
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    box-shadow: 0 0 46px rgba(96,120,255,.24), 0 22px 56px rgba(3,1,12,.60),
                inset 0 1px 0 rgba(255,255,255,.12);
}
/* 细蓝紫渐变描边（伪元素，不占布局） */
.st-key-login_card::before {
    content: ""; position: absolute; inset: 0; border-radius: 20px; padding: 1px;
    background: linear-gradient(150deg, rgba(168,85,247,.72), rgba(56,189,248,.42) 42%, rgba(168,85,247,.14) 100%);
    -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
    -webkit-mask-composite: xor; mask-composite: exclude;
    pointer-events: none;
}
.login-avatar {
    width: 84px; height: 84px; border-radius: 50%;
    margin: 0 auto 1.3rem;
    display: flex; align-items: center; justify-content: center;
    background: radial-gradient(circle at 38% 30%, #ffffff 0%, #e3e9f7 48%, #bcc5da 100%);
    box-shadow: 0 8px 22px rgba(20,30,80,.35), inset 0 -6px 14px rgba(150,165,200,.40),
                0 0 0 6px rgba(120,130,255,.06);
}

/* 单选：胶囊分段 */
.st-key-login_card [role="radiogroup"] { justify-content: center; gap: .55rem; margin-bottom: .75rem; }
.st-key-login_card [role="radiogroup"] label {
    padding: .40rem .95rem; border-radius: 999px;
    background: rgba(255,255,255,.04);
    border: 1px solid rgba(150,175,255,.18);
    transition: background .2s ease, border-color .2s ease, box-shadow .2s ease;
}
.st-key-login_card [role="radiogroup"] label:hover { border-color: rgba(170,190,255,.42); }
.st-key-login_card [role="radiogroup"] label:has(input:checked) {
    background: linear-gradient(90deg, rgba(168,85,247,.26), rgba(56,189,248,.20));
    border-color: rgba(176,196,255,.55);
    box-shadow: 0 0 18px rgba(120,140,255,.22);
}
.st-key-login_card [role="radiogroup"] label p { font-size: .9rem; color: #e2e8ff; }

.room-field {
    display: flex; align-items: center; gap: .55rem;
    background: rgba(255,255,255,.06);
    border: 1px solid rgba(160,185,255,.26);
    border-radius: 10px;
    padding: .72rem 1rem;
    margin: .2rem 0 .8rem;
    color: #e6ecff; font-size: 1rem; letter-spacing: .16em;
    font-variant-numeric: tabular-nums;
}

/* 输入框：半透明底 + 聚焦微光 */
.st-key-login_card [data-testid="stTextInput"] input {
    background: rgba(255,255,255,.06) url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='%239fb3e0' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'><path d='M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2'/><circle cx='12' cy='7' r='4'/></svg>") no-repeat 14px center !important;
    background-size: 18px 18px !important;
    border: 1px solid rgba(160,185,255,.26) !important;
    color: #eef3ff !important;
    border-radius: 10px !important;
    padding: .72rem 1rem .72rem 2.5rem !important;
    font-size: .95rem !important;
    transition: border-color .2s ease, box-shadow .2s ease !important;
}
.st-key-login_card [data-testid="stTextInput"] input::placeholder { color: rgba(190,204,238,.60) !important; }
.st-key-login_card [data-testid="stTextInput"] input:focus {
    border-color: rgba(160,205,255,.85) !important;
    box-shadow: 0 0 0 3px rgba(90,130,255,.15), 0 0 14px rgba(120,160,255,.32) !important;
}

/* 按钮 */
.st-key-login_card [data-testid="stButton"] button {
    border-radius: 12px !important;
    font-weight: 600;
    white-space: nowrap;
    transition: filter .2s ease, transform .2s ease, box-shadow .2s ease;
}
.st-key-login_card [data-testid="stButton"] button p { white-space: nowrap; }
.st-key-login_card [data-testid="stButton"] button[kind="secondary"] {
    background: rgba(255,255,255,.06) !important;
    border: 1px solid rgba(160,185,255,.26) !important;
    color: #dfe6ff !important;
    box-shadow: none !important;
    padding-left: .55rem !important;
    padding-right: .55rem !important;
}
.st-key-login_card [data-testid="stButton"] button[kind="primary"] {
    background: linear-gradient(90deg, #7c4dff 0%, #4f8dfd 100%) !important;
    border: none !important;
    color: #ffffff !important;
    font-size: 1rem !important;
    font-weight: 700;
    letter-spacing: .38em;
    padding: .72rem 0 !important;
    box-shadow: 0 10px 28px rgba(110,110,255,.42), inset 0 1px 0 rgba(255,255,255,.28);
}
.st-key-login_card [data-testid="stButton"] button[kind="primary"]:hover {
    filter: brightness(1.12);
    transform: translateY(-2px);
    box-shadow: 0 14px 32px rgba(110,120,255,.55), 0 0 22px rgba(120,150,255,.45);
}
.login-note { font-size: .72rem; color: rgba(196,206,240,.50); margin-top: .65rem; text-align: center; letter-spacing: .04em; }

/* 胶片颗粒：统一质感，几乎不可见 */
.stApp::after {
    content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 9999;
    opacity: .025; mix-blend-mode: screen;
    background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='140' height='140'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/></filter><rect width='140' height='140' filter='url(%23n)' opacity='.6'/></svg>");
}

@media (max-width: 900px) {
    .st-key-login_hero { padding: 0 .6rem 1.2rem; }
    .ktv-login-hero { min-height: 0; text-align: center; align-items: center; padding-bottom: .4rem; }
    .login-title .t1 { font-size: 1.55rem; letter-spacing: .1em; }
    .login-title .t2 { font-size: 2.2rem; }
    .login-subtitle { justify-content: center; font-size: .82rem; letter-spacing: .12em; }
    .login-hero-ring { display: none; }
}

/* === Web portal skin: editorial layout, top navigation, restrained pink accent === */
.stApp {
    background:
        radial-gradient(900px 420px at 78% 0%, rgba(242,57,145,.10), transparent 62%),
        radial-gradient(840px 560px at 5% 24%, rgba(148,62,112,.10), transparent 62%),
        linear-gradient(180deg, #0c0b0e 0%, #100d12 58%, #0c0b0e 100%) !important;
    color: #f7f2f6 !important;
}
.stAppViewBlockContainer { max-width: 1320px; padding: 1.1rem 2.1rem 4rem; }
[data-testid="stSidebar"] { background: #100e13 !important; border-right: 1px solid rgba(255,255,255,.08); }
[data-testid="stSidebar"] * { color: #ddd5df !important; }
.stTabs [data-baseweb="tab-list"] {
    display: flex; gap: 1.6rem; border-bottom: 1px solid rgba(255,255,255,.11);
    background: transparent; padding: 0 .1rem;
}
.stTabs [data-baseweb="tab"] {
    color: #a49da7 !important; background: transparent !important; border-radius: 0 !important;
    padding: .92rem .1rem !important; font-size: .85rem; font-weight: 500 !important;
}
.stTabs [data-baseweb="tab"]:hover { color: #fff !important; }
.stTabs [aria-selected="true"] {
    color: #ff78b8 !important; background: transparent !important;
    box-shadow: inset 0 -2px #f23991;
}
.ktv-card, .ktv-card-solid, .ktv-device, .ktv-rank-row {
    background: #151219; border: 1px solid rgba(255,255,255,.09);
    border-radius: 14px; backdrop-filter: none;
}
.ktv-card { padding: 1.25rem 1.4rem; }
.ktv-h2 { border-left: 0; padding-left: 0; color: #f7f2f6; font-size: 1.12rem; }
.ktv-meta { color: #938b97; }
.ktv-sub { color: #b9b1bc; }
.ktv-badge { background: rgba(242,57,145,.11); border-color: rgba(242,57,145,.30); color: #ff9bc8; }
.ktv-badge-on { background: rgba(69,196,143,.12); border-color: rgba(69,196,143,.28); color: #72e0b3; }
.ktv-next-hero {
    background: radial-gradient(ellipse at 85% 10%, rgba(242,57,145,.23), transparent 48%), #17131a;
    border: 1px solid rgba(242,57,145,.24); border-radius: 16px;
}
.ktv-next-name { background: linear-gradient(90deg,#ff85bd,#f23991); -webkit-background-clip: text; }
.stButton > button, .stForm [data-testid="stFormSubmitButton"] > button {
    background: #f23991 !important; color: #220d18 !important; border-radius: 999px !important;
    box-shadow: 0 5px 20px rgba(242,57,145,.25) !important;
}
.stButton > button:hover, .stForm [data-testid="stFormSubmitButton"] > button:hover {
    background: #ff71b2 !important; box-shadow: 0 8px 24px rgba(242,57,145,.34) !important;
}
.stChatMessage { background: #17141a !important; border: 1px solid rgba(255,255,255,.08) !important; }
.stApp [data-testid="stHeader"] { background: transparent !important; }
.stApp [data-testid="stToolbar"] { display: none; }
.web-masthead {
    display: flex; align-items: center; justify-content: space-between; gap: 1rem;
    padding: .5rem 0 1.25rem; margin-bottom: .35rem; border-bottom: 1px solid rgba(255,255,255,.08);
}
.web-brand { display: flex; align-items: center; gap: .75rem; color: #f7f2f6; font-size: 1.12rem; font-weight: 700; letter-spacing: -.04em; }
.web-brand small { display: block; color: #827a86; font-size: .55rem; letter-spacing: .22em; margin-top: .2rem; }
.web-room { color: #a49da7; font-size: .78rem; text-align: right; }
.web-room b { color: #eee8ef; font-weight: 500; }
.web-hero {
    position: relative; overflow: hidden; min-height: 250px; margin: 1.4rem 0 1.7rem;
    padding: 2.3rem 2.6rem; border-radius: 4px 16px 16px 4px;
    background: radial-gradient(ellipse at 82% 35%, rgba(242,57,145,.30), transparent 35%),
                radial-gradient(ellipse at 70% 120%, rgba(134,43,104,.34), transparent 48%),
                linear-gradient(105deg,#211720,#151219 62%,#24131e);
    border: 1px solid rgba(255,255,255,.08);
}
.web-hero:after { content: '♫'; position: absolute; right: 10%; top: 50%; transform: translateY(-50%) rotate(-13deg); color: rgba(255,126,187,.7); font-size: 6.8rem; text-shadow: 0 0 38px rgba(242,57,145,.5); }
.web-hero-kicker { color: #ff83bb; font-size: .65rem; letter-spacing: .24em; text-transform: uppercase; }
.web-hero h1 { position: relative; z-index: 1; margin: .75rem 0 .45rem; color: #faf5f8; font-size: clamp(2.1rem,4.5vw,3.8rem); line-height: 1.05; letter-spacing: -.065em; }
.web-hero h1 em { color: #ff78b8; font-style: normal; }
.web-hero p { position: relative; z-index: 1; margin: 0; color: #c2b6c1; font-size: .86rem; }
@media (max-width: 760px) {
    .stAppViewBlockContainer { padding: .8rem 1rem 3rem; }
    .stTabs [data-baseweb="tab-list"] { gap: .95rem; overflow-x: auto; }
    .stTabs [data-baseweb="tab"] { font-size: .73rem; white-space: nowrap; }
    .web-hero { min-height: 220px; padding: 1.7rem 1.4rem; }
    .web-hero:after { right: 6%; font-size: 4.2rem; opacity: .58; }
}
</style>
"""
st.markdown(KTV_CSS, unsafe_allow_html=True)

# ===================================================================== 初始化


def _apply_cps_config() -> None:
    """把 Streamlit Secrets 里的 CPS_* 注入环境变量，并重建设备驱动。

    本地开发用 .env 即可；云端部署把 CPS_* 写进 Streamlit Secrets 面板后，
    这里会让 HTTP 中控驱动的配置生效，无需改代码。
    """
    import os

    try:
        for key, val in st.secrets.items():
            if str(key).startswith("CPS_") and str(key) not in os.environ:
                os.environ[str(key)] = str(val)
    except Exception:
        pass
    from cps import driver_factory

    driver_factory.reset_active_driver()


@st.cache_resource
def _boot() -> dict:
    """建库 + 导入曲库 + 写入演示场景 + 启动守护线程。"""
    _apply_cps_config()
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

    # —— 页面级背景：舞台光柱 + 观众剪影 + 音符，压在暗紫渐变之下 ——
    st.markdown(
        "<style>"
        ":root { --ktv-login-bg: " + login_bg_url() + "; --ktv-stage: " + stage_css_url() + "; }"
        ".stApp {"
        "  background-color: #07040f !important;"
        "  background-image:"
        "    radial-gradient(1100px 620px at 18% 2%, rgba(96,72,200,.26), transparent 62%),"
        "    radial-gradient(880px 560px at 84% 0%, rgba(34,104,200,.20), transparent 60%),"
        "    var(--ktv-stage),"
        "    linear-gradient(180deg, rgba(8,4,20,.70), rgba(10,6,26,.58) 46%, rgba(6,3,16,.78)),"
        "    var(--ktv-login-bg) !important;"
        "  background-size: auto, auto, cover, auto, cover !important;"
        "  background-position: center, center, center bottom, center, center !important;"
        "  background-repeat: no-repeat !important;"
        "  background-attachment: fixed !important;"
        "}"
        "</style>",
        unsafe_allow_html=True,
    )

    # —— 左侧标题 + 右侧玻璃登录卡片 ——
    left_col, right_col = st.columns([1.5, 1], gap="large", vertical_alignment="center")

    with left_col:
        st.markdown(
            '<div class="ktv-login-hero">'
            '<div class="login-spot"></div>'
            '<div class="login-hero-ring"></div>'
            '<div class="login-kicker"><span class="dot"></span>Live Stage · 智能点歌</div>'
            '<div class="login-title"><span class="t1">KTV 智能点歌</span>'
            '<span class="t2">Agent</span></div>'
            '<div class="login-subtitle"><span class="dash"></span>'
            '<span>让音乐更简单，让聚会更有趣</span><span class="dash r"></span></div>'
            '</div>',
            unsafe_allow_html=True,
        )

    with right_col:
        with st.container(key="login_card"):
            st.markdown(
                f'<div class="login-avatar">{svg_icon("user", 40, "#9aa6bd", 1.8)}</div>',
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

            if mode == "create":
                # 开房间：自动生成房号（可变）
                col_room, col_re = st.columns([3.6, 1.2], vertical_alignment="center")
                col_room.markdown(
                    f'<div class="room-field">{svg_icon("dice", 20, "#cfd8ff")}'
                    f'房间号：{st.session_state.temp_room_id}</div>',
                    unsafe_allow_html=True,
                )
                with col_re:
                    if st.button("换", icon=":material/refresh:", key="regen_room",
                                 help="换一个房号", use_container_width=True):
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

            nickname = st.text_input(
                "昵称（必填）",
                placeholder="请输入昵称（支持中文、英文、下划线）",
                label_visibility="collapsed",
                key="login_nickname",
            )

            # 提交按钮
            submitted = st.button(
                "进入房间",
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
                        log_event(rid, "user_joined", nickname, "加入房间")
                        st.session_state.room_id = rid
                        st.session_state.current_user = nickname
                        st.session_state.authed = True
                        st.rerun()

            st.markdown(
                f'<div class="login-note">{svg_icon("bulb", 12)}'
                '423 首曲库 · Agent 可真实播放（Apple 官方 30 秒试听）</div>',
                unsafe_allow_html=True,
            )

    st.stop()


# ===================================================================== 多端同步：定时刷新的共享面板（只刷新数据区，不打扰聊天输入）

EVENT_LABELS = {
    "user_joined": "加入了房间",
    "song_added": "点了一首歌",
    "song_removed": "删掉一首歌",
    "song_started": "开始演唱",
    "song_finished": "唱完一首",
    "scheduled": "被安排下一位",
}


@st.fragment(run_every=3)
def _live_room_feed(room_id: int, limit: int = 12) -> None:
    """房间动态流：所有客户端共享同一份 DB，每 3 秒自动刷新。"""
    users = list_users(room_id)
    active = [u["name"] for u in users if u["status"] == "active"]
    st.markdown(
        f'<div class="ktv-h2" style="font-size:.95rem;margin-bottom:.25rem;">'
        f'{svg_icon("users", 15, "#cbb6ff", 1.9)}房间 {room_id} · '
        f'<span style="color:#b9c6ff;">{len(active)} 人在线</span></div>',
        unsafe_allow_html=True,
    )
    if active:
        shown = "、".join(html.escape(n) for n in active[:8])
        more = f" 等 {len(active)} 人" if len(active) > 8 else ""
        st.caption(f"{shown}{more} 在房")

    st.markdown(
        f'<div class="ktv-h2" style="font-size:.95rem;margin:.7rem 0 .35rem;">'
        f'{svg_icon("bolt", 15, "#cbb6ff", 1.9)}房间动态</div>',
        unsafe_allow_html=True,
    )
    events = list_room_events(room_id, limit=limit)
    if not events:
        st.caption("还没有动态，去点首歌热闹一下～")
        return
    for ev in events:
        label = EVENT_LABELS.get(ev["event_type"], ev["event_type"])
        actor = html.escape(ev["actor"] or "系统")
        detail = html.escape(ev["detail"])
        at = ev["at"][11:16] if len(ev["at"]) >= 16 else ev["at"]
        st.markdown(
            f'<div class="ktv-step" style="margin:.18rem 0;line-height:1.4;">'
            f'<span style="color:#8fa3d8;font-size:.68rem;">{at}</span> '
            f'<b>{actor}</b> {label} {detail}</div>',
            unsafe_allow_html=True,
        )
    st.caption("每 3 秒与房间内其他人自动同步")


@st.fragment(run_every=3)
def _live_queue_table(room_id: int) -> None:
    """点歌队列实时视图：别人点的歌 3 秒内出现在你的屏幕上。"""
    items = list_queue(room_id)
    if not items:
        st.info("队列为空，去「智能点歌大厅」点几首歌吧", icon=":material/library_music:")
        return
    rows = []
    for index, it in enumerate(items, 1):
        rows.append(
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
    st.dataframe(rows, use_container_width=True, hide_index=True, height=400)
    st.caption(f"共 {len(items)} 首 · 每 3 秒与房间内其他人同步")


@st.fragment(run_every=3)
def _now_playing(room_id: int) -> None:
    """正在播放面板：共享演唱中状态，所有客户端看到同一首歌、同一个真播放器。"""
    items = list_queue(room_id)
    singing = next((i for i in items if i["status"] == "singing"), None)

    st.markdown(
        f'<div class="ktv-h2" style="font-size:.95rem;margin-bottom:.4rem;">'
        f'{svg_icon("play", 15, "#e6d7ff", 2.0)}正在播放</div>',
        unsafe_allow_html=True,
    )
    if not singing:
        st.caption("暂未播放 · 对 Agent 说「放一首周杰伦的歌」试试")
        return

    artwork = singing.get("artwork_url") or ""
    title = html.escape(singing["title"])
    artist = html.escape(singing["artist"])
    user = html.escape(singing.get("user_name", ""))
    if artwork:
        st.markdown(
            f'<div style="display:flex;gap:.6rem;align-items:center;margin-bottom:.45rem;">'
            f'<img src="{artwork}" alt="cover" '
            f'style="width:56px;height:56px;border-radius:10px;object-fit:cover;'
            f'box-shadow:0 2px 12px rgba(124,77,255,.45);flex-shrink:0;" '
            f'onerror="this.style.display=\'none\'">'
            f'<div style="min-width:0;line-height:1.35;">'
            f'<div style="font-weight:700;color:#f0e9ff;white-space:nowrap;'
            f'overflow:hidden;text-overflow:ellipsis;">《{title}》</div>'
            f'<div style="font-size:.74rem;color:#aab4d8;">{artist}'
            + (f" · {user} 点" if user else "") +
            '</div></div></div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(f"**《{title}》** · {artist}", unsafe_allow_html=True)

    preview = singing.get("preview_url") or ""
    if preview:
        # format 用 audio/mp4 匹配 iTunes 试听（m4a/aac）
        st.audio(preview, format="audio/mp4")
    else:
        st.caption("这首暂无试听音频")
    st.caption("播放状态与房间内其他人同步")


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

    _now_playing(st.session_state.room_id)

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
            log_event(st.session_state.room_id, "user_joined", new_name.strip(), "加入房间")
            st.rerun()

    _live_room_feed(st.session_state.room_id)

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
        cur_items = list_queue(st.session_state.room_id)
        singing = next((i for i in cur_items if i["status"] == "singing"), None)
        for r in on_song_start(st.session_state.room_id):
            st.toast(r.get("message", str(r)))
        detail = f"《{singing['title']}》" if singing else "开始演唱"
        log_event(st.session_state.room_id, "song_started", st.session_state.current_user, detail)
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

_header_users = list_users(st.session_state.room_id)
_header_online = sum(1 for u in _header_users if u["status"] == "active")
st.markdown(
    f'<div class="web-masthead">'
    f'<div class="web-brand">{svg_icon("mic", 24, "#ff78b8", 1.8)}'
    f'<span>声场<small>LIVE KTV · 智能点歌</small></span></div>'
    f'<div class="web-room"><b>房间 {st.session_state.room_id}</b>　·　'
    f'<span class="ktv-dot ktv-dot-on"></span>{_header_online} 位好友在线　·　'
    f'当前点歌人 <b>{html.escape(st.session_state.current_user or "访客")}</b></div></div>',
    unsafe_allow_html=True,
)
_header_actions, _header_spacer = st.columns([1, 7])
with _header_actions:
    if st.button("退出房间", icon=":material/logout:", key="web_logout"):
        st.session_state.authed = False
        st.session_state.messages = []
        st.session_state.current_user = ""
        st.rerun()

tab_lobby, tab_queue, tab_fair, tab_cps, tab_members, tab_cps_demo = st.tabs(
    [
        "发现 / 智能点歌",
        "播放队列",
        "FairSing 轮麦",
        "房间设备",
        "成员",
        "CPS 演示",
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
    st.markdown(
        '<section class="web-hero">'
        '<div class="web-hero-kicker">YOUR NIGHT · YOUR STAGE</div>'
        '<h1>把今晚，<em>唱成主场。</em></h1>'
        '<p>好歌已就位，朋友都在线。搜一首熟悉的，或者让 Agent 替你开场。</p>'
        '</section>',
        unsafe_allow_html=True,
    )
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

        _live_room_feed(ROOM, limit=8)


# ---------------------------------------------------------------- Tab 2: 点歌队列

with tab_queue:
    items = list_queue(ROOM)
    st.markdown(
        f'<div class="ktv-h2">{svg_icon("list")}当前点歌队列</div>', unsafe_allow_html=True
    )

    _live_queue_table(ROOM)

    if items:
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
                log_event(ROOM, "song_removed", st.session_state.current_user, f"《{it['title']}》")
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
    st.caption("物理设备层，展示「感知 → 分析 → 控制 → 反馈」闭环中的设备状态。可手动测试指令。底层驱动可在软件仿真与真实 HTTP 中控之间切换。")

    # ---- 驱动状态：当前是仿真还是真实中控？是否降级？----
    _drv = get_driver()
    _drv_label = "🔌 真实 HTTP 中控" if _drv.name == "http" else "🧪 软件仿真"
    _drv_meta = _drv.name
    if _drv.name == "http":
        _drv_meta += f" · {getattr(_drv, 'base_url', '?')}"
    _s_cols = st.columns([3, 1])
    _s_cols[0].markdown(
        f"<b>当前驱动：</b>{_drv_label} <code>{_drv_meta}</code>",
        unsafe_allow_html=True,
    )
    if _s_cols[1].button("探测中控连通性", key="probe_cps_conn", width="stretch"):
        st.json(health_check())
    _last_err = getattr(_drv, "last_error", None)
    if _last_err and _last_err.get("degraded"):
        st.warning(
            f"⚠️ 中控不可用，设备数据已降级到本地仿真："
            f"{_last_err.get('error_type')} — {_last_err.get('message')}"
        )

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
