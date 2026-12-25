"""解决所有 Python 文件冲突: 保留 HEAD (本地 Phase 2/3), 删除远端旧代码。"""
import io, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONFLICT_FILES = [
    "agent/ktv_agent.py",
    "agent/prompt.py",
    "serve_combined.py",
    "wsgi.py",
]

def resolve_keep_head(filepath):
    full = os.path.join(ROOT, filepath)
    with io.open(full, "r", encoding="utf-8") as f:
        content = f.read()
    lines = content.split("\n")
    new_lines = []
    skip = False
    for line in lines:
        if line.startswith("<<<<<<< HEAD"):
            skip = True
            continue
        if line.startswith(">>>>>>> origin/main"):
            skip = False
            continue
        if skip:
            continue
        if line.startswith("======="):
            continue
        new_lines.append(line)
    with io.open(full, "w", encoding="utf-8") as f:
        f.write("\n".join(new_lines))
    print(f"  OK: {filepath}")

for f in CONFLICT_FILES:
    resolve_keep_head(f)
