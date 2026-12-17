"""科研技术 Agent 启动入口。

依赖说明：本仓库不再假设存在上层工程的 `.local-deps` 与 `.vendor`，
如果开发者本机有这两个目录，仍会被加进 sys.path 以兼容旧环境。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 兼容可选的本机依赖目录：存在才加入，不存在就跳过。
for extra in (ROOT.parent / '.local-deps', ROOT / '.vendor', ROOT.parent.parent / '.local-deps'):
    if extra.is_dir():
        sys.path.insert(0, str(extra))
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

# 优先读本 Agent 的 .env，其次读仓库根 .env。
for env_file in (ROOT / '.env', ROOT.parent.parent / '.env'):
    if env_file.is_file():
        load_dotenv(env_file)
        break

if __name__ == '__main__':
    import os
    import uvicorn

    uvicorn.run(
        'rt_agent.api:app',
        host=os.getenv('RT_BIND_HOST', '127.0.0.1'),
        port=int(os.getenv('RT_PORT', '18790')),
        access_log=False,
    )
