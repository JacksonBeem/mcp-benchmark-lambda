import Fastify from "fastify";
import { performance } from "node:perf_hooks";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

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

interface JsonRpcRequest {
  jsonrpc?: string;
  id?: string | number | null;
  method?: string;
  params?: Record<string, unknown>;
}

type JsonRpcId = string | number | null;
type RouteConfigMap = Record<string, ServerConfig[]>;

const PORT = Number.parseInt(process.env.PORT ?? "3000", 10);
const TOOL_NAME_SEPARATOR = "__";
const INSTANCE_ID = randomUUID().slice(0, 8);
const bridges = new Map<string, StdioBridge>();
let cachedToolManifest: ToolManifest | null | undefined;

function normalizeRouteKey(routeKey: string | undefined | null): string {
  const normalized = String(routeKey ?? "").trim().replace(/^\/+|\/+$/g, "");
  if (!normalized || normalized === "shared" || normalized === "root") {
    return "shared";
  }
  return normalized;
}

function parseLegacyServerConfigs(raw: string): ServerConfig[] {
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

function parseRouteConfigs(): RouteConfigMap {
  const rawConfigs = process.env.MCP_ROUTE_CONFIGS;
  if (rawConfigs && rawConfigs.trim().length > 0) {
    const parsed = JSON.parse(rawConfigs) as Record<string, unknown>;
    const routeConfigs: RouteConfigMap = {};
    for (const [rawRouteKey, rawValue] of Object.entries(parsed)) {
      if (!Array.isArray(rawValue)) {
        continue;
      }
      const routeKey = normalizeRouteKey(rawRouteKey);
      routeConfigs[routeKey] = rawValue
        .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
        .map((item) => ({
          name: String(item.name ?? "").trim(),
          command: String(item.command ?? "").trim(),
        }))
        .filter((item) => item.name.length > 0 && item.command.length > 0);
    }
    if (Object.keys(routeConfigs).length > 0) {
      return routeConfigs;
    }
  }

  const legacyConfigs = process.env.MCP_SERVER_CONFIGS;
  if (legacyConfigs && legacyConfigs.trim().length > 0) {
    return { shared: parseLegacyServerConfigs(legacyConfigs) };
  }

  throw new Error("No MCP route configuration found in MCP_ROUTE_CONFIGS or MCP_SERVER_CONFIGS");
}

const routeConfigs = parseRouteConfigs();
const allServerConfigs = Array.from(
  new Map(
    Object.values(routeConfigs)
      .flat()
      .map((config) => [config.name, config]),
  ).values(),
);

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

function getRouteServerConfigs(routeKey: string): ServerConfig[] {
  return routeConfigs[normalizeRouteKey(routeKey)] ?? [];
}

function getBridge(serverName: string): StdioBridge {
  const existing = bridges.get(serverName);
  if (existing) {
    return existing;
  }

  const config = allServerConfigs.find((item) => item.name === serverName);
  if (!config) {
    throw new Error(`Unknown server: ${serverName}`);
  }

  const { cmd, args } = splitCommand(config.command);
  const bridge = new StdioBridge(cmd, args);
  bridges.set(serverName, bridge);
  return bridge;
}

function withDurationHeaders(startMs: number, baseHeaders: Record<string, string> = {}): Record<string, string> {
  return {
    ...baseHeaders,
    "X-Duration-Ms": (performance.now() - startMs).toFixed(2),
  };
}

function logMcpEvent(phase: string, details: Record<string, unknown>): void {
  console.log(
    `[ec2-mcp-trace] ${JSON.stringify({
      phase,
      instance: INSTANCE_ID,
      pid: process.pid,
      ...details,
    })}`,
  );
}

function jsonRpcResult(id: JsonRpcId, result: Record<string, unknown>): Record<string, unknown> {
  return { jsonrpc: "2.0", id, result };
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
  return { jsonrpc: "2.0", id, error: errorBody };
}

async function collectToolDefinitions(routeKey: string): Promise<ToolDefinition[]> {
  const routeServerNames = new Set(getRouteServerConfigs(routeKey).map((config) => config.name));
  const manifest = loadToolManifest();
  if (manifest) {
    return manifest.tools.filter((tool) => {
      if (!tool.name.includes(TOOL_NAME_SEPARATOR)) {
        return true;
      }
      const [serverName] = tool.name.split(TOOL_NAME_SEPARATOR, 1);
      return routeServerNames.has(serverName);
    });
  }

  const tools: ToolDefinition[] = [];
  for (const config of getRouteServerConfigs(routeKey)) {
    const bridge = getBridge(config.name);
    const names = await bridge.listTools();
    for (const toolName of names) {
      tools.push({
        name: `${config.name}${TOOL_NAME_SEPARATOR}${toolName}`,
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

async function resolveToolCall(
  routeKey: string,
  toolName: string,
): Promise<{ serverName: string; bareToolName: string }> {
  const routeServerNames = new Set(getRouteServerConfigs(routeKey).map((config) => config.name));

  if (toolName.includes(TOOL_NAME_SEPARATOR)) {
    const [serverName, bareToolName] = toolName.split(TOOL_NAME_SEPARATOR, 2);
    if (!serverName || !bareToolName) {
      throw new Error(`Invalid tool name "${toolName}". Expected "server${TOOL_NAME_SEPARATOR}tool".`);
    }
    if (!routeServerNames.has(serverName)) {
      throw new Error(`Tool "${toolName}" is not available on route "${normalizeRouteKey(routeKey)}".`);
    }
    return { serverName, bareToolName };
  }

  if (toolName.includes("/")) {
    const [serverName, bareToolName] = toolName.split("/", 2);
    if (!serverName || !bareToolName) {
      throw new Error(`Invalid tool name "${toolName}". Expected "server/tool".`);
    }
    if (!routeServerNames.has(serverName)) {
      throw new Error(`Tool "${toolName}" is not available on route "${normalizeRouteKey(routeKey)}".`);
    }
    return { serverName, bareToolName };
  }

  const manifest = loadToolManifest();
  if (manifest?.toolsByServer) {
    const matches = Object.entries(manifest.toolsByServer)
      .filter(([serverName, toolNames]) => {
        return routeServerNames.has(serverName) && Array.isArray(toolNames) && toolNames.includes(toolName);
      })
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
  for (const config of getRouteServerConfigs(routeKey)) {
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

function parseJsonRpcBody(body: unknown): JsonRpcRequest {
  if (typeof body === "string") {
    return JSON.parse(body) as JsonRpcRequest;
  }
  if (typeof body === "object" && body !== null) {
    return body as JsonRpcRequest;
  }
  return {} as JsonRpcRequest;
}

const fastify = Fastify({ logger: false });

async function handleMcp(request: { method: string; body: unknown; url: string }, reply: any, routeKey: string) {
  const startMs = performance.now();
  const normalizedRouteKey = normalizeRouteKey(routeKey);
  const routeServers = getRouteServerConfigs(normalizedRouteKey);
  const sessionId = String(request.method === "HEAD" ? randomUUID() : randomUUID());
  const baseHeaders = { "Mcp-Session-Id": sessionId };

  if (routeServers.length === 0) {
    return reply.code(404).headers(withDurationHeaders(startMs, baseHeaders)).send({
      error: `Unknown route "${normalizedRouteKey}"`,
    });
  }

  logMcpEvent("request_start", {
    method: request.method,
    route: normalizedRouteKey,
    path: request.url,
    sessionId,
    serverCount: routeServers.length,
  });

  if (request.method === "HEAD") {
    return reply
      .code(200)
      .headers(withDurationHeaders(startMs, { ...baseHeaders, "X-MCP-Transport": "streamable-http" }))
      .send();
  }

  let rpcRequest: JsonRpcRequest;
  try {
    rpcRequest = parseJsonRpcBody(request.body);
  } catch {
    return reply
      .code(400)
      .headers(withDurationHeaders(startMs, baseHeaders))
      .send(jsonRpcError(null, -32700, "Parse error"));
  }

  const id = rpcRequest.id ?? null;
  const rpcMethod = rpcRequest.method;
  if (rpcRequest.jsonrpc !== "2.0" || typeof rpcMethod !== "string") {
    return reply
      .code(400)
      .headers(withDurationHeaders(startMs, baseHeaders))
      .send(jsonRpcError(id, -32600, "Invalid Request"));
  }

  try {
    if (rpcMethod === "initialize") {
      return reply
        .code(200)
        .headers(withDurationHeaders(startMs, baseHeaders))
        .send(
          jsonRpcResult(id, {
            protocolVersion: "2024-11-05",
            capabilities: { tools: {} },
            serverInfo: { name: "mcp-benchmark-ec2", version: "1.0.0" },
          }),
        );
    }

    if (rpcMethod === "notifications/initialized") {
      return reply.code(202).headers(withDurationHeaders(startMs, baseHeaders)).send();
    }

    if (rpcMethod === "tools/list") {
      const tools = await collectToolDefinitions(normalizedRouteKey);
      return reply
        .code(200)
        .headers(withDurationHeaders(startMs, baseHeaders))
        .send(jsonRpcResult(id, { tools }));
    }

    if (rpcMethod === "tools/call") {
      const params = (rpcRequest.params ?? {}) as Record<string, unknown>;
      const rawName = params.name;
      const args = (params.arguments ?? {}) as Record<string, unknown>;
      if (typeof rawName !== "string" || rawName.trim().length === 0) {
        return reply
          .code(400)
          .headers(withDurationHeaders(startMs, baseHeaders))
          .send(jsonRpcError(id, -32602, "Invalid params: name is required"));
      }

      const { serverName, bareToolName } = await resolveToolCall(normalizedRouteKey, rawName);
      const bridge = getBridge(serverName);
      const bridgeResp = await bridge.callTool(bareToolName, args);
      if (bridgeResp.error) {
        return reply
          .code(200)
          .headers(withDurationHeaders(startMs, baseHeaders))
          .send(jsonRpcError(id, bridgeResp.error.code, bridgeResp.error.message));
      }

      return reply
        .code(200)
        .headers(withDurationHeaders(startMs, baseHeaders))
        .send(jsonRpcResult(id, (bridgeResp.result ?? {}) as Record<string, unknown>));
    }

    return reply
      .code(404)
      .headers(withDurationHeaders(startMs, baseHeaders))
      .send(jsonRpcError(id, -32601, `Method not found: ${rpcMethod}`));
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return reply
      .code(500)
      .headers(withDurationHeaders(startMs, baseHeaders))
      .send(jsonRpcError(id, -32603, "Internal error", { message }));
  }
}

async function handleHealth(reply: any, routeKey: string) {
  const startMs = performance.now();
  const normalizedRouteKey = normalizeRouteKey(routeKey);
  const routeServers = getRouteServerConfigs(normalizedRouteKey);

  if (routeServers.length === 0) {
    return reply
      .code(404)
      .headers(withDurationHeaders(startMs))
      .send({ status: "error", error: `Unknown route "${normalizedRouteKey}"` });
  }

  const results: Record<string, string[]> = {};
  for (const config of routeServers) {
    const bridge = getBridge(config.name);
    results[config.name] = await bridge.listTools();
  }

  return reply
    .code(200)
    .headers(withDurationHeaders(startMs, { "X-Tier": normalizedRouteKey }))
    .send({ status: "ok", route: normalizedRouteKey, servers: results });
}

fastify.route({
  method: ["HEAD", "POST"],
  url: "/mcp",
  handler: async (request, reply) => handleMcp(request, reply, "shared"),
});

fastify.route({
  method: ["HEAD", "POST"],
  url: "/:tier/mcp",
  handler: async (request, reply) => {
    const { tier } = request.params as { tier: string };
    return handleMcp(request, reply, tier);
  },
});

fastify.get("/health", async (_request, reply) => handleHealth(reply, "shared"));
fastify.get("/:tier/health", async (request, reply) => {
  const { tier } = request.params as { tier: string };
  return handleHealth(reply, tier);
});

export async function startServer(): Promise<void> {
  await fastify.listen({ port: PORT, host: "0.0.0.0" });
  console.log(
    `EC2 MCP server listening on port ${PORT} with routes ${Object.keys(routeConfigs)
      .sort()
      .join(", ")} (PID ${process.pid})`,
  );
}

async function stopServer(): Promise<void> {
  for (const bridge of bridges.values()) {
    bridge.kill();
  }
  bridges.clear();
  await fastify.close();
}

process.on("SIGINT", () => {
  void stopServer().finally(() => process.exit(0));
});
process.on("SIGTERM", () => {
  void stopServer().finally(() => process.exit(0));
});

if (import.meta.url === `file://${process.argv[1]}`) {
  void startServer();
}
