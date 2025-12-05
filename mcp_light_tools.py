"""工具提供方客户端：向 WS MCP 网关注册并执行打招呼/灯控工具"""
import asyncio
import json
import logging
import os
import uuid
from typing import Dict

import websockets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("MCP_LIGHT_PROVIDER")

STATE = {"light": "off"}
TOOLS = [
    {
        "name": "greet_user",
        "description": "向用户打招呼，可选 name 参数",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "称呼，默认朋友"}
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "control_light",
        "description": "控制灯的开关，action 支持 on/off/toggle/turn_on/turn_off",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["on", "off", "toggle", "turn_on", "turn_off"],
                }
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]


def handle_greet(args: Dict) -> Dict:
    name = args.get("name") or "朋友"
    message = f"你好，{name}！今天需要我做些什么？"
    logger.info("greet_user => %s", message)
    return {"status": "success", "result": {"message": message}}


# TODO: 实现调用 HA 灯光控制功能
def handle_light(args: Dict) -> Dict:
    action = (args.get("action") or "toggle").lower()
    if action in ("on", "turn_on"):
        STATE["light"] = "on"
    elif action in ("off", "turn_off"):
        STATE["light"] = "off"
    elif action == "toggle":
        STATE["light"] = "off" if STATE["light"] == "on" else "on"
    else:
        return {"status": "error", "result": {"error": f"未知动作 {action}"}}
    logger.info("control_light => %s", STATE["light"])
    return {"status": "success", "result": {"status": STATE["light"]}}


HANDLERS = {
    "greet_user": handle_greet,
    "control_light": handle_light,
}


async def send_registration(ws):
    request_id = f"register-{uuid.uuid4()}"
    message = {
        "type": "register_tools",
        "request_id": request_id,
        "payload": {"tools": TOOLS},
    }
    await ws.send(json.dumps(message))
    logger.info("已发送工具注册请求 %s", request_id)


async def handle_message(ws, message: dict):
    msg_type = message.get("type")
    request_id = message.get("request_id")
    if msg_type == "registration_ack":
        logger.info("注册结果: %s", message.get("payload") or message)
    elif msg_type == "execute_tool":
        tool_name = message.get("tool_name")
        args = message.get("args", {})
        handler = HANDLERS.get(tool_name)
        if not handler:
            response = {
                "type": "tool_response",
                "request_id": request_id,
                "payload": {"status": "error", "result": {"error": f"未知工具 {tool_name}"}},
            }
        else:
            payload = handler(args)
            response = {"type": "tool_response", "request_id": request_id, "payload": payload}
        await ws.send(json.dumps(response))
    elif msg_type == "error":
        logger.error("服务器错误: %s", message.get("message"))
    else:
        logger.info("忽略消息: %s", message)


async def run_provider():
    endpoint = os.getenv("MCP_ENDPOINT", "ws://localhost:8765")
    backoff = 2
    while True:
        try:
            logger.info("连接至 MCP 网关 %s", endpoint)
            async with websockets.connect(endpoint) as ws:
                await send_registration(ws)
                backoff = 2
                async for raw in ws:
                    try:
                        await handle_message(ws, json.loads(raw))
                    except json.JSONDecodeError:
                        logger.error("收到无法解析的消息: %s", raw)
        except Exception as exc:
            logger.warning("连接断开: %s，%s 秒后重连", exc, backoff)
            await asyncio.sleep(min(backoff, 30))
            backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    try:
        asyncio.run(run_provider())
    except KeyboardInterrupt:
        logger.info("停止工具提供方")
