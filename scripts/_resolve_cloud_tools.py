"""解决 cloud_tools.py 冲突: 保留 HEAD (本地 Phase 3), 删除远端旧代码。"""
import io, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, "agent", "cloud_tools.py")

with io.open(F, "r", encoding="utf-8") as f:
    content = f.read()

# 找到冲突区域
lines = content.split("\n")
new_lines = []
skip = False
for i, line in enumerate(lines):
    if line.startswith("<<<<<<< HEAD"):
        skip = True
        continue
    if line.startswith(">>>>>>> origin/main"):
        skip = False
        continue
    if skip:
        # 这是远端旧代码, 跳过
        continue
    new_lines.append(line)

# 清理可能的残留 ======= 行
new_lines = [l for l in new_lines if not l.startswith("=======")]

with io.open(F, "w", encoding="utf-8") as f:
    f.write("\n".join(new_lines))

print(f"OK: cloud_tools.py 冲突已解决, 保留本地 Phase 3")
