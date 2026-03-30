#!/usr/bin/env node

import { resolve } from "node:path";
import { writeFileSync } from "node:fs";
import process from "node:process";

import { StdioBridge } from "../../wrapper/dist/stdio-bridge.js";

const TOOL_NAME_SEPARATOR = "__";

function parseArgs(argv) {
  const values = {
    root: "",
    servers: "",
    output: "",
    timeoutMs: "60000",
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--root") {
      values.root = argv[i + 1] ?? "";
      i += 1;
      continue;
    }
    if (arg === "--servers") {
      values.servers = argv[i + 1] ?? "";
      i += 1;
      continue;
    }
    if (arg === "--output") {
      values.output = argv[i + 1] ?? "";
      i += 1;
      continue;
    }
    if (arg === "--timeout-ms") {
      values.timeoutMs = argv[i + 1] ?? "";
      i += 1;
      continue;
    }
  }

  if (!values.root || !values.output) {
    throw new Error("Usage: node generate-tool-manifest.mjs --root <tier-root> --servers <mcp-servers> --output <json>");
  }
  return values;
}

function parseServerConfigs(raw) {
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

function splitCommand(command) {
  const parts = command.split(/\s+/).filter(Boolean);
  if (parts.length === 0) {
    throw new Error(`Invalid server command: "${command}"`);
  }
  const [cmd, ...args] = parts;
  return { cmd, args };
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const root = resolve(args.root);
  const outputPath = resolve(args.output);
  const serverConfigs = parseServerConfigs(args.servers);
  const timeoutMs = Number.parseInt(args.timeoutMs, 10);
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new Error(`Invalid --timeout-ms value: ${args.timeoutMs}`);
  }
  const tools = [];
  const toolsByServer = {};
  const bridges = [];

  const previousCwd = process.cwd();
  process.chdir(root);

  try {
    for (const config of serverConfigs) {
      console.log(`Discovering tools for ${config.name}...`);
      const { cmd, args: serverArgs } = splitCommand(config.command);
      const bridge = new StdioBridge(cmd, serverArgs, timeoutMs, timeoutMs);
      bridges.push(bridge);
      let bareToolNames;
      try {
        bareToolNames = await bridge.listTools();
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new Error(`Failed while discovering tools for ${config.name}: ${message}`);
      }
      toolsByServer[config.name] = bareToolNames;
      console.log(`  ${config.name}: ${bareToolNames.length} tools`);

      for (const bareToolName of bareToolNames) {
        tools.push({
          name: `${config.name}${TOOL_NAME_SEPARATOR}${bareToolName}`,
          description: `Tool ${bareToolName} from ${config.name}`,
          inputSchema: {
            type: "object",
            additionalProperties: true,
          },
          annotations: {
            legacy_name: `${config.name}/${bareToolName}`,
          },
        });
      }
    }
  } finally {
    for (const bridge of bridges) {
      try {
        bridge.kill();
      } catch {
        // Ignore cleanup failures during manifest generation.
      }
    }
    process.chdir(previousCwd);
  }

  const payload = {
    generatedAt: new Date().toISOString(),
    serverCount: serverConfigs.length,
    toolCount: tools.length,
    tools,
    toolsByServer,
  };

  writeFileSync(outputPath, `${JSON.stringify(payload, null, 2)}\n`, "utf8");
  console.log(`Wrote tool manifest: ${outputPath}`);
  console.log(`Servers: ${serverConfigs.length}  Tools: ${tools.length}`);
}

main().catch((error) => {
  const message = error instanceof Error ? error.message : String(error);
  console.error(`ERROR: ${message}`);
  process.exitCode = 1;
});
