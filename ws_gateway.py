"""简化版 WebSocket MCP 网关，负责连接工具提供方与调用方"""
import asyncio
import contextlib
import json
import logging
import os
import urllib.request
import uuid

import websockets

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger('MCP_WS_GATEWAY')

connected_clients = {}
client_registry = {}
tool_to_client_map = {}
pending_forwarded_requests = {}

LOG_NGROK_DOMAIN = os.getenv('LOG_NGROK_DOMAIN', 'true').lower() not in {'0', 'false', 'no'}
NGROK_API_URL = os.getenv('NGROK_API_URL', 'http://ngrok:4040/api/tunnels')


def _is_orchestrator(client_id):
    registry = client_registry.get(client_id)
    return bool(registry) and not registry["tools"]


def _orchestrator_targets():
    for websocket, client_id in list(connected_clients.items()):
        closed = False
        try:
            closed = websocket.closed
        except AttributeError:
            # 旧版本 websockets.ServerConnection 没有 closed 属性
            pass
        if closed:
            continue
        if _is_orchestrator(client_id):
            yield websocket, client_id


def _collect_registered_tools():
    tools = []
    for tool_name, client_id in tool_to_client_map.items():
        registry = client_registry.get(client_id)
        if not registry:
            continue
        schema = registry["tools"].get(tool_name)
        if schema:
            tools.append(schema)
    return tools


def _tool_catalog_payload():
    return {
        "type": "tools_catalog",
        "payload": {
            "tools": _collect_registered_tools()
        }
    }


async def send_tool_catalog(websocket, client_id, reason="manual"):
    if not _is_orchestrator(client_id):
        logger.debug("客户端 %s 并非编排端，跳过工具列表推送[%s]", client_id, reason)
        return
    payload = _tool_catalog_payload()
    tool_count = len(payload["payload"]["tools"])
    try:
        await websocket.send(json.dumps(payload, ensure_ascii=False))
        logger.info("已向编排客户端 %s 下发工具列表，共 %s 个工具 [%s]", client_id, tool_count, reason)
    except Exception as exc:
        logger.warning("发送工具列表失败: %s", exc)


async def broadcast_tool_catalog(reason="update"):
    payload = _tool_catalog_payload()
    targets = list(_orchestrator_targets())
    if not targets:
        logger.debug("暂无编排客户端，跳过工具列表广播[%s]", reason)
        return
    message = json.dumps(payload, ensure_ascii=False)
    send_tasks = [ws.send(message) for ws, _ in targets]
    results = await asyncio.gather(*send_tasks, return_exceptions=True)
    failed = [res for res in results if isinstance(res, Exception)]
    if failed:
        logger.warning("部分编排客户端接收工具列表失败[%s]: %s", reason, failed)
    else:
        logger.info("已向 %s 个编排客户端广播工具列表[%s]", len(targets), reason)


def _pretty(obj):
    try:
        return json.dumps(obj, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(obj)


async def _fetch_ngrok_payload():
    def _do_request():
        with urllib.request.urlopen(NGROK_API_URL, timeout=5) as resp:
            return json.loads(resp.read().decode('utf-8'))

    return await asyncio.to_thread(_do_request)


async def log_ngrok_domain_once():
    if not LOG_NGROK_DOMAIN or not NGROK_API_URL:
        logger.info('已跳过 ngrok 域名日志输出')
        return

    logger.info('等待 ngrok 隧道信息: %s', NGROK_API_URL)
    last_error_logged = 0.0
    loop = asyncio.get_running_loop()

    while True:
        try:
            payload = await _fetch_ngrok_payload()
            tunnels = payload.get('tunnels') or []
            urls = [t.get('public_url') for t in tunnels if t.get('public_url')]
            if urls:
                logger.info('ngrok 已就绪，外网域名: %s', ', '.join(urls))
                return
            logger.debug('尚未获取到 ngrok 域名，继续等待')
        except Exception as exc:
            now = loop.time()
            if now - last_error_logged > 15:
                logger.info('尚未获取到 ngrok 域名: %s，稍后重试', exc)
                last_error_logged = now
        await asyncio.sleep(2)


async def handle_message(websocket, client_id, message_data):
    message_type = message_data.get("type")
    payload = message_data.get("payload", {})
    request_id = message_data.get("request_id")
    logger.info("收到客户端 %s 消息: %s", client_id, _pretty(message_data))

    if message_type == "register_tools":
        tools_to_register = payload.get("tools", [])
        if not isinstance(tools_to_register, list):
            await websocket.send(json.dumps({"type": "error", "request_id": request_id, "message": "tools 字段必须为数组"}))
            return

        if client_id not in client_registry:
            client_registry[client_id] = {"websocket": websocket, "tools": {}}

        registered_tool_names = []
        for tool_schema in tools_to_register:
            tool_name = tool_schema.get("name")
            if not tool_name:
                continue
            logger.info("注册工具 %s", tool_name)
            client_registry[client_id]["tools"][tool_name] = tool_schema
            tool_to_client_map[tool_name] = client_id
            registered_tool_names.append(tool_name)

        await websocket.send(json.dumps({
            "type": "registration_ack",
            "request_id": request_id,
            "registered_tools": registered_tool_names,
            "status": "success"
        }))
        await broadcast_tool_catalog("tools_registered")

    elif message_type == "call_tool":
        tool_name = payload.get("tool_name")
        tool_args = payload.get("args", {})
        logger.info("转发调用: tool=%s args=%s", tool_name, _pretty(tool_args))
        original_caller_websocket = websocket
        original_caller_request_id = request_id

        if not tool_name:
            await original_caller_websocket.send(json.dumps({"type": "error", "request_id": original_caller_request_id, "message": "tool_name 缺失"}))
            return
        if tool_name not in tool_to_client_map:
            await original_caller_websocket.send(json.dumps({"type": "error", "request_id": original_caller_request_id, "message": f"未找到工具 {tool_name}"}))
            return

        target_client_id = tool_to_client_map[tool_name]
        provider = client_registry.get(target_client_id)
        if not provider:
            await original_caller_websocket.send(json.dumps({"type": "error", "request_id": original_caller_request_id, "message": f"工具 {tool_name} 已下线"}))
            return

        provider_request_id = str(uuid.uuid4())
        pending_forwarded_requests[provider_request_id] = (original_caller_websocket, original_caller_request_id)
        await provider["websocket"].send(json.dumps({
            "type": "execute_tool",
            "request_id": provider_request_id,
            "tool_name": tool_name,
            "args": tool_args
        }))

    elif message_type == "tool_response":
        provider_req_id = request_id
        if provider_req_id not in pending_forwarded_requests:
            logger.warning("收到未知的 tool_response: %s", provider_req_id)
            return
        original_ws, original_req_id = pending_forwarded_requests.pop(provider_req_id)
        await original_ws.send(json.dumps({
            "type": "tool_result",
            "request_id": original_req_id,
            "payload": payload
        }))

    else:
        await websocket.send(json.dumps({"type": "error", "request_id": request_id, "message": f"未知消息类型 {message_type}"}))


async def cleanup_client(client_id, websocket):
    if websocket in connected_clients:
        connected_clients.pop(websocket, None)
    registry = client_registry.pop(client_id, None)
    if not registry:
        return
    removed = False
    for tool_name in list(registry["tools"].keys()):
        if tool_to_client_map.get(tool_name) == client_id:
            tool_to_client_map.pop(tool_name, None)
            logger.info("工具 %s 已反注册", tool_name)
            removed = True
    if removed:
        await broadcast_tool_catalog("tools_removed")


async def client_handler(websocket, path=None):
    client_id = str(uuid.uuid4())
    connected_clients[websocket] = client_id
    client_registry[client_id] = {"websocket": websocket, "tools": {}}
    logger.info("客户端 %s 连入 %s", client_id, path)
    await send_tool_catalog(websocket, client_id, reason="client_connected")
    try:
        async for message in websocket:
            try:
                message_data = json.loads(message)
            except json.JSONDecodeError:
                await websocket.send(json.dumps({"type": "error", "message": "JSON 无法解析"}))
                continue
            await handle_message(websocket, client_id, message_data)
    except websockets.ConnectionClosed:
        logger.info("客户端 %s 断开", client_id)
    finally:
        await cleanup_client(client_id, websocket)


async def main():
    host = os.getenv('WS_HOST', '0.0.0.0')
    port = int(os.getenv('WS_PORT', '8765'))
    logger.info("启动 WebSocket 服务 ws://%s:%s", host, port)
    ngrok_task = None
    if LOG_NGROK_DOMAIN:
        ngrok_task = asyncio.create_task(log_ngrok_domain_once())
    try:
        async with websockets.serve(client_handler, host, port):
            await asyncio.Future()
    finally:
        if ngrok_task and not ngrok_task.done():
            ngrok_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ngrok_task


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("服务退出")
