"""支持 `python -m civ5_agent_console.llm_gateway <subcmd>` 的模块执行入口。

模块职责：
    将 `python -m civ5_agent_console.llm_gateway` 转发至 `cli.main()` 并以标准退出码退出。

依赖边界与关联红线（M3-R02 / D-03 / D-05）：
    - 仅允许依赖同包 `.cli`；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`，代码字面量严禁出现禁止参数。
"""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
