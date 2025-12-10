"""基于 WebSocket 的简易网关：WS <-> FastMCP (streamable-http/SSE) 桥接."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

import websockets
from websockets.legacy.server import WebSocketServerProtocol

from fastmcp.client import Client

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("MCP_WS_GATEWAY")


def _parse_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError:
        logger.warning("无法解析 %r 为浮点数，忽略", value)
        return None


def build_provider_url() -> str:
    if url := os.getenv("MCP_PROVIDER_URL"):
        return url
    scheme = os.getenv("MCP_PROVIDER_SCHEME", "http")
    host = os.getenv("MCP_PROVIDER_HOST", "mcp-tool-provider")
    port = os.getenv("MCP_PROVIDER_PORT", "8766")
    path = os.getenv("MCP_PROVIDER_PATH", "/mcp")
    return f"{scheme}://{host}:{port}{path}"


def normalize_path(path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


async def send_json(ws: WebSocketServerProtocol, data: Any) -> None:
    await ws.send(json.dumps(data, ensure_ascii=False))


async def handle_connection(
    websocket: WebSocketServerProtocol,
    provider_url: str,
    init_timeout: float,
) -> None:
    logger.info("WS 连接建立 (path=%s)，准备连接上游 %s", getattr(websocket, "path", "/"), provider_url)
    try:
        async with Client(provider_url, init_timeout=init_timeout) as client:
            tools = await client.list_tools()
            await send_json(
                websocket,
                {
                    "type": "tools_catalog",
                    "payload": {"tools": [t.model_dump(mode="json") for t in tools]},
                },
            )

            async for raw in websocket:
                try:
                    msg = json.loads(raw)
                except Exception:
                    await send_json(websocket, {"type": "error", "error": "invalid_json"})
                    continue

                if not isinstance(msg, dict):
                    await send_json(websocket, {"type": "error", "error": "invalid_payload"})
                    continue

                if msg.get("type") != "call_tool":
                    await send_json(websocket, {"type": "error", "error": "unsupported_type"})
                    continue

                request_id = msg.get("request_id")
                payload = msg.get("payload") or {}
                tool_name = payload.get("tool_name")
                args = payload.get("args") or {}
                if not tool_name:
                    await send_json(
                        websocket,
                        {"type": "error", "request_id": request_id, "error": "tool_name_required"},
                    )
                    continue

                logger.info("调用上游工具: %s, args=%s", tool_name, args)
                try:
                    result = await client.call_tool_mcp(tool_name, arguments=args)
                    await send_json(
                        websocket,
                        {
                            "type": "tool_result",
                            "request_id": request_id,
                            "payload": result.model_dump(mode="json"),
                        },
                    )
                except Exception as e:  # noqa: BLE001
                    logger.exception("调用上游工具异常")
                    await send_json(
                        websocket,
                        {
                            "type": "error",
                            "request_id": request_id,
                            "error": f"call_tool_failed: {e}",
                        },
                    )
    except Exception as e:  # noqa: BLE001
        logger.exception("WS 会话异常: %s", e)
    finally:
        logger.info("WS 连接已关闭")


def main() -> None:
    gateway_host = os.getenv("WS_HOST", "0.0.0.0")
    gateway_port = int(os.getenv("WS_PORT", "8765"))
    gateway_path = normalize_path(os.getenv("WS_PATH", "/mcp"))
    provider_url = build_provider_url()
    init_timeout = _parse_float(os.getenv("MCP_PROVIDER_INIT_TIMEOUT")) or 10

    logger.info("WS 网关监听 %s:%s%s -> %s", gateway_host, gateway_port, gateway_path, provider_url)

    async def runner() -> None:
        async with websockets.serve(
            lambda ws: handle_connection(ws, provider_url, init_timeout),
            gateway_host,
            gateway_port,
        ):
            await asyncio.Future()  # 挂起以保持事件循环

    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        logger.info("MCP WS 网关已停止")


if __name__ == "__main__":
    main()
