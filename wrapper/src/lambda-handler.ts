import { performance } from "node:perf_hooks";
import { randomUUID } from "node:crypto";
import type { APIGatewayProxyEventV2, APIGatewayProxyResultV2 } from "aws-lambda";

import { StdioBridge } from "./stdio-bridge.js";

interface ServerConfig {
  name: string;
  command: string;
}

function parseServerConfigs(raw: string): ServerConfig[] {
  return raw
    .split(",")
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0)
    .map((entry) => {
      const separatorIndex = entry.indexOf(":");
      if (separatorIndex < 1) {
        throw new Error(`Invalid MCP_SERVERS entry: "${entry}"`);
      }
      return {
        name: entry.slice(0, separatorIndex).trim(),
        command: entry.slice(separatorIndex + 1).trim(),
      };
    });
}

const serverConfigs = parseServerConfigs(process.env.MCP_SERVERS ?? "");
const bridges = new Map<string, StdioBridge>();
const TOOL_NAME_SEPARATOR = "__";

function splitCommand(command: string): { cmd: string; args: string[] } {
  const parts = command.split(/\s+/).filter(Boolean);
  if (parts.length === 0) {
    throw new Error(`Invalid server command: "${command}"`);
  }
  const [cmd, ...args] = parts;
  return { cmd, args };
}

function getBridge(serverName: string): StdioBridge {
  const existing = bridges.get(serverName);
  if (existing) {
    return existing;
  }

  const config = serverConfigs.find((item) => item.name === serverName);
  if (!config) {
    throw new Error(`Unknown server: ${serverName}`);
  }

  const { cmd, args } = splitCommand(config.command);
  const bridge = new StdioBridge(cmd, args);
  bridges.set(serverName, bridge);
  return bridge;
}

function decodeBody(event: APIGatewayProxyEventV2): string {
  if (!event.body) {
    return "{}";
  }

  if (event.isBase64Encoded) {
    return Buffer.from(event.body, "base64").toString("utf8");
  }
  return event.body;
}

function jsonResponse(
  statusCode: number,
  body: Record<string, unknown>,
  headers: Record<string, string> = {},
): APIGatewayProxyResultV2 {
  return {
    statusCode,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
    body: JSON.stringify(body),
  };
}

interface JsonRpcRequest {
  jsonrpc?: string;
  id?: string | number | null;
  method?: string;
  params?: Record<string, unknown>;
}

type JsonRpcId = string | number | null;

function jsonRpcResult(id: JsonRpcId, result: Record<string, unknown>): Record<string, unknown> {
  return {
    jsonrpc: "2.0",
    id,
    result,
  };
}

function jsonRpcError(
  id: JsonRpcId,
  code: number,
  message: string,
  data?: Record<string, unknown>,
): Record<string, unknown> {
  const errorBody: Record<string, unknown> = { code, message };
  if (data) {
    errorBody.data = data;
  }
  return {
    jsonrpc: "2.0",
    id,
    error: errorBody,
  };
}

function isMcpEndpoint(pathParts: string[]): boolean {
  if (pathParts.length === 0) {
    return true;
  }
  if (pathParts.length === 1 && pathParts[0] === "mcp") {
    return true;
  }
  return pathParts.length === 2 && pathParts[1] === "mcp";
}

function sessionIdFromEvent(event: APIGatewayProxyEventV2): string {
  const directHeader = event.headers?.["Mcp-Session-Id"] ?? event.headers?.["mcp-session-id"];
  if (directHeader && directHeader.trim().length > 0) {
    return directHeader.trim();
  }
  return randomUUID();
}

async function collectToolDefinitions(selectedServerName: string | null): Promise<Array<Record<string, unknown>>> {
  const tools: Array<Record<string, unknown>> = [];
  for (const config of serverConfigs) {
    if (selectedServerName && config.name !== selectedServerName) {
      continue;
    }
    const bridge = getBridge(config.name);
    const names = await bridge.listTools();
    for (const toolName of names) {
      const connectorSafeName = `${config.name}${TOOL_NAME_SEPARATOR}${toolName}`;
      tools.push({
        name: connectorSafeName,
        description: `Tool ${toolName} from ${config.name}`,
        inputSchema: {
          type: "object",
          additionalProperties: true,
        },
        annotations: {
          legacy_name: `${config.name}/${toolName}`,
        },
      });
    }
  }
  return tools;
}

async function resolveToolCall(toolName: string): Promise<{ serverName: string; bareToolName: string }> {
  if (toolName.includes(TOOL_NAME_SEPARATOR)) {
    const [serverName, bareToolName] = toolName.split(TOOL_NAME_SEPARATOR, 2);
    if (!serverName || !bareToolName) {
      throw new Error(`Invalid tool name "${toolName}". Expected "server${TOOL_NAME_SEPARATOR}tool".`);
    }
    return { serverName, bareToolName };
  }

  if (toolName.includes("/")) {
    const [serverName, bareToolName] = toolName.split("/", 2);
    if (!serverName || !bareToolName) {
      throw new Error(`Invalid tool name "${toolName}". Expected "server/tool".`);
    }
    return { serverName, bareToolName };
  }

  const matches: Array<{ serverName: string; bareToolName: string }> = [];
  for (const config of serverConfigs) {
    const bridge = getBridge(config.name);
    const names = await bridge.listTools();
    if (names.includes(toolName)) {
      matches.push({ serverName: config.name, bareToolName: toolName });
    }
  }

  if (matches.length === 0) {
    throw new Error(`Unknown tool "${toolName}"`);
  }
  if (matches.length > 1) {
    throw new Error(`Ambiguous tool "${toolName}". Use "server${TOOL_NAME_SEPARATOR}tool" format.`);
  }
  return matches[0];
}

async function handleMcpRequest(
  event: APIGatewayProxyEventV2,
  pathParts: string[],
  startMs: number,
): Promise<APIGatewayProxyResultV2> {
  const method = (event.requestContext.http.method ?? "").toUpperCase();
  const sessionId = sessionIdFromEvent(event);
  // /mcp and /{tier}/mcp both represent the same transport endpoint for the
  // current Lambda's configured server set, so do not treat tier as server name.
  const selectedServerName: string | null = null;
  const baseHeaders: Record<string, string> = {
    "Mcp-Session-Id": sessionId,
    "X-Duration-Ms": (performance.now() - startMs).toFixed(2),
  };

  if (method === "HEAD") {
    return {
      statusCode: 200,
      headers: {
        ...baseHeaders,
        "X-MCP-Transport": "streamable-http",
      },
    };
  }

  if (method !== "POST") {
    return jsonResponse(
      405,
      { error: "Method not allowed" },
      { ...baseHeaders, Allow: "POST,HEAD" },
    );
  }

  let rpcRequest: JsonRpcRequest;
  try {
    rpcRequest = JSON.parse(decodeBody(event)) as JsonRpcRequest;
  } catch {
    return jsonResponse(
      400,
      jsonRpcError(null, -32700, "Parse error"),
      baseHeaders,
    );
  }

  const id = rpcRequest.id ?? null;
  const rpcMethod = rpcRequest.method;
  if (rpcRequest.jsonrpc !== "2.0" || typeof rpcMethod !== "string") {
    return jsonResponse(
      400,
      jsonRpcError(id, -32600, "Invalid Request"),
      baseHeaders,
    );
  }

  try {
    if (rpcMethod === "initialize") {
      return jsonResponse(
        200,
        jsonRpcResult(id, {
          protocolVersion: "2024-11-05",
          capabilities: {
            tools: {},
          },
          serverInfo: {
            name: "mcp-benchmark-lambda",
            version: "1.0.0",
          },
        }),
        baseHeaders,
      );
    }

    if (rpcMethod === "notifications/initialized") {
      return {
        statusCode: 202,
        headers: baseHeaders,
      };
    }

    if (rpcMethod === "tools/list") {
      const tools = await collectToolDefinitions(selectedServerName);
      return jsonResponse(
        200,
        jsonRpcResult(id, { tools }),
        baseHeaders,
      );
    }

    if (rpcMethod === "tools/call") {
      const params = (rpcRequest.params ?? {}) as Record<string, unknown>;
      const rawName = params.name;
      const args = (params.arguments ?? {}) as Record<string, unknown>;
      if (typeof rawName !== "string" || rawName.trim().length === 0) {
        return jsonResponse(
          400,
          jsonRpcError(id, -32602, "Invalid params: name is required"),
          baseHeaders,
        );
      }
      const { serverName, bareToolName } = await resolveToolCall(rawName);
      const bridge = getBridge(serverName);
      const bridgeResp = await bridge.callTool(bareToolName, args);
      if (bridgeResp.error) {
        return jsonResponse(
          200,
          jsonRpcError(id, bridgeResp.error.code, bridgeResp.error.message),
          baseHeaders,
        );
      }
      return jsonResponse(
        200,
        jsonRpcResult(id, (bridgeResp.result ?? {}) as Record<string, unknown>),
        baseHeaders,
      );
    }

    return jsonResponse(
      404,
      jsonRpcError(id, -32601, `Method not found: ${rpcMethod}`),
      baseHeaders,
    );
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return jsonResponse(
      500,
      jsonRpcError(id, -32603, "Internal error", { message }),
      baseHeaders,
    );
  }
}

export async function handler(event: APIGatewayProxyEventV2): Promise<APIGatewayProxyResultV2> {
  const startMs = performance.now();
  const rawPathParts = (event.rawPath ?? "").split("/").filter(Boolean);
  const stage = event.requestContext.stage;
  const pathParts = stage && rawPathParts[0] === stage ? rawPathParts.slice(1) : rawPathParts;

  // MCP transport endpoints: /mcp, /{tier}/mcp, and HEAD / for discovery.
  if (isMcpEndpoint(pathParts)) {
    return handleMcpRequest(event, pathParts, startMs);
  }

  // Health endpoint: /{tier}/health
  if (pathParts.length === 2 && pathParts[1] === "health") {
    const [tier] = pathParts;
    try {
      const results: Record<string, string[]> = {};
      for (const config of serverConfigs) {
        const bridge = getBridge(config.name);
        results[config.name] = await bridge.listTools();
      }
      return jsonResponse(
        200,
        { status: "ok", tier, servers: results },
        { "X-Duration-Ms": (performance.now() - startMs).toFixed(2), "X-Tier": tier },
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      return jsonResponse(
        500,
        { status: "error", error: message },
        { "X-Duration-Ms": (performance.now() - startMs).toFixed(2) },
      );
    }
  }

  // Tool endpoint: /{tier}/{serverName}/{toolName}
  if (pathParts.length < 3) {
    return jsonResponse(400, { error: "Path must be /{tier}/{serverName}/{toolName}" });
  }

  if ((event.requestContext.http.method ?? "").toUpperCase() !== "POST") {
    return jsonResponse(405, { error: "Method not allowed" }, { Allow: "POST" });
  }

  const [tier, serverName, toolName] = pathParts;

  let payload: Record<string, unknown> = {};
  try {
    payload = JSON.parse(decodeBody(event)) as Record<string, unknown>;
  } catch {
    return jsonResponse(
      400,
      { error: "Invalid JSON body" },
      { "X-Duration-Ms": (performance.now() - startMs).toFixed(2) },
    );
  }

  try {
    const bridge = getBridge(serverName);
    const result = await bridge.callTool(toolName, payload);
    const durationMs = performance.now() - startMs;

    return {
      statusCode: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Duration-Ms": durationMs.toFixed(2),
        "X-Server": serverName,
        "X-Tool": toolName,
        "X-Tier": tier,
      },
      body: JSON.stringify(result),
    };
  } catch (error) {
    const durationMs = performance.now() - startMs;
    const message = error instanceof Error ? error.message : String(error);
    const statusCode = message.startsWith("Unknown server:") ? 404 : 502;
    return jsonResponse(
      statusCode,
      { error: message },
      { "X-Duration-Ms": durationMs.toFixed(2), "X-Tier": tier },
    );
  }
}
