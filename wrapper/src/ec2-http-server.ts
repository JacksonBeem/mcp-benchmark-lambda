import Fastify from "fastify";
import { performance } from "node:perf_hooks";

import { StdioBridge } from "./stdio-bridge.js";

interface ServerConfig {
  name: string;
  command: string;
}

const PORT = Number.parseInt(process.env.PORT ?? "3000", 10);
const serverConfigs: ServerConfig[] = JSON.parse(process.env.MCP_SERVER_CONFIGS ?? "[]") as ServerConfig[];
const bridges = new Map<string, StdioBridge>();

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

const fastify = Fastify({ logger: false });

fastify.get("/:tier/health", async (request) => {
  const { tier } = request.params as { tier: string };
  const results: Record<string, string[]> = {};

  for (const config of serverConfigs) {
    const bridge = getBridge(config.name);
    results[config.name] = await bridge.listTools();
  }

  return { status: "ok", tier, servers: results };
});

fastify.post("/:tier/:serverName/:toolName", async (request, reply) => {
  const { serverName, toolName, tier } = request.params as Record<string, string>;
  const startMs = performance.now();

  try {
    const bridge = getBridge(serverName);
    const body = (request.body ?? {}) as Record<string, unknown>;
    const result = await bridge.callTool(toolName, body);
    const durationMs = performance.now() - startMs;

    reply.headers({
      "X-Duration-Ms": durationMs.toFixed(2),
      "X-Server": serverName,
      "X-Tool": toolName,
      "X-Tier": tier,
    });
    return result;
  } catch (error) {
    const durationMs = performance.now() - startMs;
    const message = error instanceof Error ? error.message : String(error);
    const statusCode = message.startsWith("Unknown server:") ? 404 : 502;
    reply.status(statusCode).headers({ "X-Duration-Ms": durationMs.toFixed(2) });
    return { error: message };
  }
});

export async function startServer(): Promise<void> {
  await fastify.listen({ port: PORT, host: "0.0.0.0" });
  // Keep this log line simple for PM2 process visibility.
  console.log(`EC2 MCP server listening on port ${PORT} (PID ${process.pid})`);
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
