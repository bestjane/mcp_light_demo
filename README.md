# MCP Light Service

## 项目概述
以 FastMCP 生态实现一个标准 MCP（Multi-Channel Processor）灯控示例：`mcp_light_tools.py` 作为工具提供方（tool provider），注册问候和灯控对象；`ws_gateway.py` 作为代理网关（FastMCPProxy），对外暴露统一工具目录并将 `call_tool` 源源不断地转发至上游工具服务。配合 Docker Compose 与 ngrok，可以快速验证 MCP 工具的发现与调用流程。

## 关键组件
- `mcp_light_tools.py`：FastMCP 工具服务，注册 `greet_user` 与 `control_light`，并在内存中维护灯的状态。
- `ws_gateway.py`：FastMCPProxy 网关，消费环境变量描述的工具提供方 URL，运行在 8765 端口，提供标准 MCP 接口。
- `docker-compose.yml` / `Dockerfile`：统一构建并运行网关、工具提供方、ngrok，并让外部也能通过 ngrok 访问 MCP 接口。
- `requirements.txt`：只需 `fastmcp`，具体依赖由其自动拉取，保持镜像最小。

## 快速启动

### 纯 Python 调试（推荐两终端）
1. 创建虚拟环境并安装依赖：
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. 启动工具提供方（默认监听 `0.0.0.0:8766/mcp`）：
   ```bash
   PROVIDER_PORT=8766 python mcp_light_tools.py
   ```
3. 再开一个终端启动代理网关，将请求转发到提供方：
   ```bash
   MCP_PROVIDER_URL=http://localhost:8766/mcp WS_PORT=8765 python ws_gateway.py
   ```
   启动完成后，可通过 FastMCP 客户端或支持 MCP 的编排端访问 `http://localhost:8765/mcp`。

### Docker Compose
```bash
docker-compose up --build
```
默认会启动三台容器：
- `mcp-tool-provider`：运行在 8766 端口，提供 `greet_user`/`control_light` 工具；
- `mcp-ws-hub`：在 8765 提供 FastMCP（`/mcp`）接口；
- `ngrok`：将本地 `mcp-ws-hub` 暴露到外网，控制面板在 4040 端口。

## 环境变量
- **提供方（`mcp_light_tools.py`）**
  - `PROVIDER_HOST` / `PROVIDER_PORT` / `PROVIDER_PATH`：HTTP MCP 接口绑定地址（默认 `0.0.0.0:8766/mcp`）。
  - `PROVIDER_TRANSPORT`：可选 `http` 或 `streamable-http`（默认 `http`）。
  - `PROVIDER_LOG_LEVEL`：控制 FastMCP/uvicorn 日志级别。
- **网关（`ws_gateway.py`）**
- `WS_HOST` / `WS_PORT` / `WS_PATH` / `WS_TRANSPORT`：网关对外监听参数，当前默认 `/mcp`。
  - `MCP_PROVIDER_URL`：目标工具提供方完整 URL（也可通过 `MCP_PROVIDER_SCHEME/HOST/PORT/PATH` 组合）。
  - `MCP_PROVIDER_INIT_TIMEOUT`：与提供方初始握手的超时时间（秒，默认 10 秒）。
- **ngrok**（如启用）继续使用 `NGROK_AUTHTOKEN` 及 ngrok 官方配置。

## 工具说明
1. `greet_user`：接受可选 `name` 参数，返回一条问候语。  
2. `control_light`：接受 `action`，枚举 `on` / `off` / `toggle` / `turn_on` / `turn_off`，维护 `STATE["light"]` 的开关状态。  
以上工具通过 FastMCP 注册后，网关可自动通过 `list_tools` 告知编排端。

## 调用示例
```bash
python - <<'PY'
import asyncio

from fastmcp import Client


async def main():
    async with Client("http://localhost:8765/") as client:
        print(await client.call_tool("greet_user", {"name": "小爱"}))
        print(await client.call_tool("control_light", {"action": "on"}))


asyncio.run(main())
PY
```

## 未来方向
- 可将更多真实工具（如 Home Assistant API）以 FastMCP 工具形式接入提供方。  
- 网关可继续扩展权限、路由策略、或挂载多个上游工具服务。  
