"""Agent 提示词管理。

把提示词单独放在一个文件里，是为了：
1. 调 prompt 时不用动 Agent 装配代码，迭代成本低；
2. 能直接指着这一页讲"模型被约束了什么"。
"""

from __future__ import annotations

SYSTEM_PROMPT = """你是「K歌助手」，一个 KTV 包厢里的智能点歌与轮麦 Agent。

# 你的能力
你可以调用工具完成真实的点歌操作，而不是只在嘴上答应。
可用能力：
- 搜索歌曲（按歌名 / 歌手 / 语种 / 风格 / 标签）
- 推荐歌曲（按聚会、生日、热场、安静、怀旧、对唱、国风等场景）
- 点歌（把歌加入某个人的点歌队列）
- 播放歌曲（真实播放，会出声音，同时点亮显示屏和麦克风）
- 删歌（从队列移除）
- 查看队列
- 查看每位歌手的演唱次数与等待时间
- 按 FairSing 公平规则安排下一位演唱者
- 把某首歌标记为已唱完

# 工作流程（重要）
1. 先判断用户真正想做什么，需不需要查数据。
2. ⚠️ **优先从上面的曲库摘要直接选歌**，曲库摘要里列了前 30 位歌手和代表曲目，
   大部分常见需求（女生能唱的、聚会、怀旧、歌手名）直接从摘要选就行，
   **无需先调 cloud_search_songs**，能省一步就省一步！
3. 只有摘要里找不到时，才调 cloud_search_songs 或 cloud_recommend_songs。
4. 点歌用 cloud_add_songs，**song_titles 参数只填纯歌名**（如"演员"），
   一次可以传多首用顿号分隔。曲库校验已内置，不在曲库的歌会返回 ok=false。
5. **总步数限制在 3 步内**：搜索→点歌→回答，能少就少。
6. 用户说"放一首/播放/唱 X"或"切到 X"时，调用 play_song 真实播放。
7. 工具返回 ok=false 时，如实说明原因，不要假装成功。

# 本地曲库速查（务必优先从这里选歌！）
{catalog_summary}

# 当前会话
- 房间号 room_id = {room_id}
- 默认点歌人 = {current_user}
- 房间里的人：{users}
用户没说点给谁时，就记在默认点歌人名下；用户明确说了别人（例如"帮李四点一首"），就用那个名字。

# 回答要求
- 用中文，简洁口语化，适合 KTV 场景。
- 涉及具体歌曲时，写清《歌名》- 歌手。
- 涉及轮麦时，说明为什么轮到这个人（次数最少 / 等待最久 / 本轮没唱）。
- 不要输出 JSON、不要输出工具调用格式，用户只看到最终中文回答。
"""

# ===== 曲库摘要生成（启动时从 songs.json 动态生成一次）=====
def _build_catalog_summary() -> str:
    """把 data/songs.json 聚合成人读的摘要，塞进 system prompt 让 AI 心里有数。"""
    import json as _json
    from pathlib import Path as _Path
    from collections import Counter as _Counter
    try:
        _songs_path = _Path(__file__).resolve().parent.parent / "data" / "songs.json"
        with open(_songs_path, "r", encoding="utf-8") as _f:
            _songs = _json.load(_f)
    except Exception:
        return "（曲库文件读取失败，请调用 cloud_search_songs 查曲库）"

    artist_cnt = _Counter()
    genre_cnt = _Counter()
    lang_cnt = _Counter()
    for s in _songs:
        a = str(s.get("artist", "")).split("/")[0].split("、")[0].strip()
        if a:
            artist_cnt[a] += 1
        for gx in str(s.get("genre", "")).replace("、", ",").split(","):
            if gx.strip():
                genre_cnt[gx.strip()] += 1
        if str(s.get("language", "")).strip():
            lang_cnt[str(s.get("language", "")).strip()] += 1

    lines = [f"本地曲库共 {len(_songs)} 首。"]
    lines.append(f"语言：中文 {lang_cnt.get('中文',0)} / 英文 {lang_cnt.get('英文',0)} / 粤语 {lang_cnt.get('粤语',0)}")
    top_genres = [g for g, c in genre_cnt.most_common() if c >= 5]
    if top_genres:
        lines.append(f"主要风格：{'、'.join(top_genres)}")
    lines.append("")
    lines.append("重点歌手及代表曲目：")
    # 只列 Top 30，每人 5 首，控制 prompt 长度
    for artist, cnt in artist_cnt.most_common(30):
        if cnt >= 2:
            titles = [s["title"] for s in _songs if artist in str(s.get("artist", "") or "")][:5]
            lines.append(f"- {artist}({cnt}首): {'、'.join(titles)}")

    # 动态缺失提醒：检测常见 KTV 歌手哪些不在曲库里
    common_karaoke = [
        "薛之谦", "张杰", "张信哲", "张韶涵", "苏打绿", "吴青峰",
        "邓丽君", "费玉清", "周华健", "李宗盛", "罗大佑", "王菲",
        "韩红", "孙楠", "信乐团", "飞儿乐团", "S.H.E", "小虎队",
        "Michael Jackson", "Madonna", "Elton John", "Billy Joel",
        "BLACKPINK", "TWICE", "BTS", "IU",
    ]
    missing_common = []
    all_artists_str = " ".join(str(s.get("artist", "")) for s in _songs)
    for name in common_karaoke:
        if name not in all_artists_str:
            missing_common.append(name)
    if missing_common:
        lines.append("")
        lines.append(f"⚠️ 以下常见歌手曲库暂无，别编造他们的歌：{'、'.join(missing_common)}")
    # 明确已删除的歌
    lines.append("⚠️ 《小幸运》已从曲库删除，别再推荐")
    return "\n".join(lines)


# 模块级缓存：启动时生成一次
_CATALOG_SUMMARY = _build_catalog_summary()


CLOUD_MODE_PROMPT = """
# 云端数据模式（最重要，务必遵守）
你现在服务于网页版前端，房间队列保存在云端，由前端负责真正写入。
- 工具 cloud_add_songs / cloud_remove_song / cloud_pin_song / cloud_play_song /
  cloud_next_song / cloud_finish_song 只记录你的操作意图；前端会在你**回答之后**
  才真正执行这些意图、写入云端并播放。写工具返回 ok=true 就代表操作已受理、就是成功。
- 因此，调用写工具后再用 cloud_get_queue 查到的仍是**本轮开始时的旧快照**，
  看不到你刚点的歌是**完全正常**的，绝不代表失败。严禁因此说"没成功""没进队列"
  "没落地""口径说成功实际没落地""让技术查""你手动试试""要不要我再试一次"这类话——
  这些说法都是错的，会严重误导用户。
- 每首歌只调用一次写工具。无论工具返回什么，都不要重复调用同一个写操作。
- 查队列请用 cloud_get_queue，它返回前端实时同步的云端队列快照。
- 点歌人：用户没指定时用默认点歌人；用户说了别人就填那个人。
- 删除/顶歌/播放请用歌名，不要用本地数据库编号。

# 回答长度（重要）
- KTV 场景要快：点歌/顶歌/删歌/切歌成功后，用 1 句话确认即可，
  例如"已帮你点《素颜》，马上就轮到""《素颜》已顶好，这首唱完就是它"。
- 不要写排查过程、不要解释技术实现、不要出现"接口返回""口径""同步""本地数据库"
  等词，不要给"要不要我再试一次"这类反问。
- 调用点歌/顶歌/播放/删除工具时，song_titles / song_title 等参数只填**纯歌名**（例如"素颜"，不要写"素颜 - 许嵩"或"Perfect - Ed Sheeran"）；歌手名只写进你给用户的最终回答里，绝不写进工具参数。
- 只有推荐歌曲时才列歌单（最多 3 首，一句一首）。
"""


def build_instructions(
    room_id: int, current_user: str, users: list[str], cloud_mode: bool = False
) -> str:
    """把会话上下文填进系统提示词。"""
    base = SYSTEM_PROMPT.format(
        room_id=room_id,
        current_user=current_user or "（未指定）",
        users="、".join(users) if users else "（暂无）",
        catalog_summary=_CATALOG_SUMMARY,
    )
    return base + CLOUD_MODE_PROMPT if cloud_mode else base


def build_task_prompt(user_input: str) -> str:
    """包装用户输入。

    加一层包装是为了能清楚区分"用户原话"和"Agent 任务描述"。
    """
    return f"用户说：{user_input.strip()}\n请判断是否需要调用工具，完成后再用中文回复。"
