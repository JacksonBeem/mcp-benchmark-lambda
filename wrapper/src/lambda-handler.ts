import { performance } from "node:perf_hooks";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { APIGatewayProxyEventV2, APIGatewayProxyResultV2 } from "aws-lambda";

import { StdioBridge } from "./stdio-bridge.js";

interface ServerConfig {
  name: string;
  command: string;
}

interface ToolDefinition {
  name: string;
  description: string;
  inputSchema: {
    type: "object";
    additionalProperties: true;
  };
  annotations?: {
    legacy_name?: string;
  };
}

interface ToolManifest {
  generatedAt?: string;
  serverCount?: number;
  toolCount?: number;
  tools: ToolDefinition[];
  toolsByServer?: Record<string, string[]>;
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
const CONTAINER_INSTANCE_ID = randomUUID().slice(0, 8);
let cachedToolManifest: ToolManifest | null | undefined;

function splitCommand(command: string): { cmd: string; args: string[] } {
  const parts = command.split(/\s+/).filter(Boolean);
  if (parts.length === 0) {
    throw new Error(`Invalid server command: "${command}"`);
  }
  const [cmd, ...args] = parts;
  return { cmd, args };
}

function loadToolManifest(): ToolManifest | null {
  if (cachedToolManifest !== undefined) {
    return cachedToolManifest;
  }

  const manifestPath = join(process.cwd(), "tool-manifest.json");
  if (!existsSync(manifestPath)) {
    cachedToolManifest = null;
    return cachedToolManifest;
  }

  try {
    const raw = JSON.parse(readFileSync(manifestPath, "utf8")) as Partial<ToolManifest>;
    if (!Array.isArray(raw.tools)) {
      throw new Error("tool-manifest.json missing tools array");
    }

    const tools = raw.tools.filter((tool): tool is ToolDefinition => {
      return (
        typeof tool === "object" &&
        tool !== null &&
        typeof tool.name === "string" &&
        typeof tool.description === "string"
      );
    });

    const toolsByServer =
      raw.toolsByServer && typeof raw.toolsByServer === "object" ? raw.toolsByServer : undefined;

    cachedToolManifest = {
      generatedAt: raw.generatedAt,
      serverCount: raw.serverCount,
      toolCount: raw.toolCount ?? tools.length,
      tools,
      toolsByServer,
    };
    return cachedToolManifest;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.error(`[mcp-manifest] Failed to load tool-manifest.json: ${message}`);
    cachedToolManifest = null;
    return cachedToolManifest;
  }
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

function withDurationHeaders(
  startMs: number,
  baseHeaders: Record<string, string> = {},
): Record<string, string> {
  return {
    ...baseHeaders,
    "X-Duration-Ms": (performance.now() - startMs).toFixed(2),
  };
}

function logMcpEvent(
  phase: string,
  details: Record<string, unknown>,
): void {
  const payload = {
    phase,
    instance: CONTAINER_INSTANCE_ID,
    pid: process.pid,
    ...details,
  };
  console.log(`[mcp-trace] ${JSON.stringify(payload)}`);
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

async function collectToolDefinitions(selectedServerName: string | null): Promise<ToolDefinition[]> {
  const manifest = loadToolManifest();
  if (manifest) {
    if (!selectedServerName) {
      return manifest.tools;
    }
    const prefix = `${selectedServerName}${TOOL_NAME_SEPARATOR}`;
    return manifest.tools.filter((tool) => tool.name.startsWith(prefix));
  }

  const tools: ToolDefinition[] = [];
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

  const manifest = loadToolManifest();
  if (manifest?.toolsByServer) {
    const matches = Object.entries(manifest.toolsByServer)
      .filter(([, toolNames]) => Array.isArray(toolNames) && toolNames.includes(toolName))
      .map(([serverName]) => ({ serverName, bareToolName: toolName }));

    if (matches.length === 1) {
      return matches[0];
    }
    if (matches.length > 1) {
      throw new Error(`Ambiguous tool "${toolName}". Use "server${TOOL_NAME_SEPARATOR}tool" format.`);
    }
    throw new Error(`Unknown tool "${toolName}"`);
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
  const tier = pathParts.length === 2 ? pathParts[0] : "shared";
  const requestId = event.requestContext.requestId ?? "unknown";
  // /mcp and /{tier}/mcp both represent the same transport endpoint for the
  // current Lambda's configured server set, so do not treat tier as server name.
  const selectedServerName: string | null = null;
  const baseHeaders: Record<string, string> = {
    "Mcp-Session-Id": sessionId,
  };

  logMcpEvent("request_start", {
    requestId,
    method,
    tier,
    path: event.rawPath ?? "",
    sessionId,
  });

  if (method === "HEAD") {
    logMcpEvent("request_success", {
      requestId,
      method,
      tier,
      sessionId,
      durationMs: Number((performance.now() - startMs).toFixed(2)),
      statusCode: 200,
    });
    return {
      statusCode: 200,
      headers: withDurationHeaders(startMs, {
        ...baseHeaders,
        "X-MCP-Transport": "streamable-http",
      }),
    };
  }

  if (method !== "POST") {
    logMcpEvent("request_rejected", {
      requestId,
      method,
      tier,
      sessionId,
      statusCode: 405,
      reason: "method_not_allowed",
    });
    return jsonResponse(
      405,
      { error: "Method not allowed" },
      withDurationHeaders(startMs, { ...baseHeaders, Allow: "POST,HEAD" }),
    );
  }

  let rpcRequest: JsonRpcRequest;
  try {
    rpcRequest = JSON.parse(decodeBody(event)) as JsonRpcRequest;
  } catch {
    logMcpEvent("request_rejected", {
      requestId,
      method,
      tier,
      sessionId,
      statusCode: 400,
      reason: "parse_error",
    });
    return jsonResponse(
      400,
      jsonRpcError(null, -32700, "Parse error"),
      withDurationHeaders(startMs, baseHeaders),
    );
  }

  const id = rpcRequest.id ?? null;
  const rpcMethod = rpcRequest.method;
  if (rpcRequest.jsonrpc !== "2.0" || typeof rpcMethod !== "string") {
    logMcpEvent("request_rejected", {
      requestId,
      method,
      tier,
      sessionId,
      rpcId: id,
      statusCode: 400,
      reason: "invalid_request",
    });
    return jsonResponse(
      400,
      jsonRpcError(id, -32600, "Invalid Request"),
      withDurationHeaders(startMs, baseHeaders),
    );
  }

  try {
    if (rpcMethod === "initialize") {
      logMcpEvent("rpc_initialize", {
        requestId,
        tier,
        sessionId,
        rpcId: id,
      });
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
        withDurationHeaders(startMs, baseHeaders),
      );
    }

    if (rpcMethod === "notifications/initialized") {
      logMcpEvent("rpc_initialized_notification", {
        requestId,
        tier,
        sessionId,
      });
      return {
        statusCode: 202,
        headers: withDurationHeaders(startMs, baseHeaders),
      };
    }

    if (rpcMethod === "tools/list") {
      const manifest = loadToolManifest();
      logMcpEvent("rpc_tools_list_start", {
        requestId,
        tier,
        sessionId,
        rpcId: id,
        configuredServers: serverConfigs.map((config) => config.name),
        manifestLoaded: Boolean(manifest),
        manifestToolCount: manifest?.toolCount ?? null,
      });
      const tools = await collectToolDefinitions(selectedServerName);
      logMcpEvent("rpc_tools_list_success", {
        requestId,
        tier,
        sessionId,
        rpcId: id,
        toolCount: tools.length,
      });
      return jsonResponse(
        200,
        jsonRpcResult(id, { tools }),
        withDurationHeaders(startMs, baseHeaders),
      );
    }

    if (rpcMethod === "tools/call") {
      const params = (rpcRequest.params ?? {}) as Record<string, unknown>;
      const rawName = params.name;
      const args = (params.arguments ?? {}) as Record<string, unknown>;
      if (typeof rawName !== "string" || rawName.trim().length === 0) {
        logMcpEvent("request_rejected", {
          requestId,
          tier,
          sessionId,
          rpcId: id,
          statusCode: 400,
          reason: "missing_tool_name",
        });
        return jsonResponse(
          400,
          jsonRpcError(id, -32602, "Invalid params: name is required"),
          withDurationHeaders(startMs, baseHeaders),
        );
      }
      logMcpEvent("rpc_tools_call_start", {
        requestId,
        tier,
        sessionId,
        rpcId: id,
        toolName: rawName,
        argumentKeys: Object.keys(args),
      });
      const { serverName, bareToolName } = await resolveToolCall(rawName);
      logMcpEvent("rpc_tools_call_resolved", {
        requestId,
        tier,
        sessionId,
        rpcId: id,
        toolName: rawName,
        serverName,
        bareToolName,
      });
      const bridge = getBridge(serverName);
      const bridgeResp = await bridge.callTool(bareToolName, args);
      if (bridgeResp.error) {
        logMcpEvent("rpc_tools_call_error", {
          requestId,
          tier,
          sessionId,
          rpcId: id,
          toolName: rawName,
          serverName,
          bareToolName,
          errorCode: bridgeResp.error.code,
          errorMessage: bridgeResp.error.message,
        });
        return jsonResponse(
          200,
          jsonRpcError(id, bridgeResp.error.code, bridgeResp.error.message),
          withDurationHeaders(startMs, baseHeaders),
        );
      }
      logMcpEvent("rpc_tools_call_success", {
        requestId,
        tier,
        sessionId,
        rpcId: id,
        toolName: rawName,
        serverName,
        bareToolName,
        durationMs: Number((performance.now() - startMs).toFixed(2)),
      });
      return jsonResponse(
        200,
        jsonRpcResult(id, (bridgeResp.result ?? {}) as Record<string, unknown>),
        withDurationHeaders(startMs, baseHeaders),
      );
    }

    logMcpEvent("request_rejected", {
      requestId,
      tier,
      sessionId,
      rpcId: id,
      statusCode: 404,
      reason: "method_not_found",
      rpcMethod,
    });
    return jsonResponse(
      404,
      jsonRpcError(id, -32601, `Method not found: ${rpcMethod}`),
      withDurationHeaders(startMs, baseHeaders),
    );
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    logMcpEvent("request_error", {
      requestId,
      tier,
      sessionId,
      rpcId: id,
      rpcMethod,
      errorMessage: message,
      durationMs: Number((performance.now() - startMs).toFixed(2)),
    });
    return jsonResponse(
      500,
      jsonRpcError(id, -32603, "Internal error", { message }),
      withDurationHeaders(startMs, baseHeaders),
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
      logMcpEvent("health_start", {
        requestId: event.requestContext.requestId ?? "unknown",
        tier,
        path: event.rawPath ?? "",
      });
      const results: Record<string, string[]> = {};
      for (const config of serverConfigs) {
        const bridge = getBridge(config.name);
        results[config.name] = await bridge.listTools();
      }
      logMcpEvent("health_success", {
        requestId: event.requestContext.requestId ?? "unknown",
        tier,
        serverCount: Object.keys(results).length,
      });
      return jsonResponse(
        200,
        { status: "ok", tier, servers: results },
        { "X-Duration-Ms": (performance.now() - startMs).toFixed(2), "X-Tier": tier },
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      logMcpEvent("health_error", {
        requestId: event.requestContext.requestId ?? "unknown",
        tier,
        errorMessage: message,
      });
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
    logMcpEvent("legacy_tool_call_start", {
      requestId: event.requestContext.requestId ?? "unknown",
      tier,
      serverName,
      toolName,
      argumentKeys: Object.keys(payload),
    });
    const result = await bridge.callTool(toolName, payload);
    const durationMs = performance.now() - startMs;
    logMcpEvent("legacy_tool_call_success", {
      requestId: event.requestContext.requestId ?? "unknown",
      tier,
      serverName,
      toolName,
      durationMs: Number(durationMs.toFixed(2)),
    });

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
    logMcpEvent("legacy_tool_call_error", {
      requestId: event.requestContext.requestId ?? "unknown",
      tier,
      serverName,
      toolName,
      statusCode,
      errorMessage: message,
      durationMs: Number(durationMs.toFixed(2)),
    });
    return jsonResponse(
      statusCode,
      { error: message },
      { "X-Duration-Ms": durationMs.toFixed(2), "X-Tier": tier },
    );
  }
}
