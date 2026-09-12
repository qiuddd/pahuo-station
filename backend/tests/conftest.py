import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 测试环境同样执行列迁移（模型加了列而库未迁移时会直接报错）
from app.migrations import run_migrations  # noqa: E402

run_migrations()
