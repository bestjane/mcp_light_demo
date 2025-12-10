"""FastMCP 灯控工具提供方：注册问候与灯控工具，让 MCP 编排方调用。"""
from __future__ import annotations

import logging
import os
from typing import Literal

from fastmcp import FastMCP

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("MCP_LIGHT_PROVIDER")

STATE = {"light": "off"}
Action = Literal["on", "off", "toggle", "turn_on", "turn_off"]


def create_light_provider() -> FastMCP:
    """构建并返回一个注册好工具的 FastMCP 服务实例。"""

    mcp = FastMCP(
        name="MCP Light Provider",
        instructions="简单的灯控/打招呼工具。通过 MCP call_tool 接口控制状态。",
        version="0.1.0",
        website_url="https://github.com/gofastmcp/fastmcp",
    )

    @mcp.tool(name="greet_user", description="向用户问好，可选 name 参数")
    def greet_user(name: str | None = None) -> dict[str, str]:
        """返回友好的问候语。"""
        nickname = name or "朋友"
        message = f"你好，{nickname}！今天需要我做些什么？"
        logger.info("greet_user => %s", message)
        return {"message": message}

    @mcp.tool(
        name="control_light",
        description="切换灯的状态，支持 on/off/toggle/turn_on/turn_off",
    )
    def control_light(action: Action = "toggle") -> dict[str, str]:
        """基于 action 计算新的灯状态并返回结果。"""
        normalized = action.lower()
        if normalized in {"on", "turn_on"}:
            STATE["light"] = "on"
        elif normalized in {"off", "turn_off"}:
            STATE["light"] = "off"
        elif normalized == "toggle":
            STATE["light"] = "off" if STATE["light"] == "on" else "on"
        else:
            logger.warning("收到未知动作：%s", action)
            return {"status": "error", "result": {"error": f"未知动作 {action}"}}
        logger.info("control_light => %s", STATE["light"])
        return {"status": STATE["light"]}

    return mcp


def main() -> None:
    """启动 HTTP transport 的 FastMCP 服务。"""
    provider_host = os.getenv("PROVIDER_HOST", "0.0.0.0")
    provider_port = int(os.getenv("PROVIDER_PORT", "8766"))
    provider_path = os.getenv("PROVIDER_PATH", "/mcp")
    provider_transport = os.getenv("PROVIDER_TRANSPORT", "http")
    log_level = os.getenv("PROVIDER_LOG_LEVEL", "INFO")

    mcp = create_light_provider()
    logger.info(
        "准备在 %s:%s%s 上启动灯控工具提供方（transport=%s）",
        provider_host,
        provider_port,
        provider_path,
        provider_transport,
    )

    try:
        mcp.run(
            transport=provider_transport,
            host=provider_host,
            port=provider_port,
            path=provider_path,
            log_level=log_level,
        )
    except KeyboardInterrupt:
        logger.info("灯控工具提供方已停止")


if __name__ == "__main__":
    main()
