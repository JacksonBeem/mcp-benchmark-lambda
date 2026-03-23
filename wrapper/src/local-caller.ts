// Usage:
// node dist/local-caller.js "node servers/math-mcp/build/index.js" "add" '{"firstNumber":1,"secondNumber":2}'

import { StdioBridge } from "./stdio-bridge.js";

const [, , serverCommand, toolName, argsJson] = process.argv;

if (!serverCommand || !toolName) {
  console.error(
    'Usage: node dist/local-caller.js "<server command>" "<tool name|__LIST_TOOLS__>" [\'<json payload>\']',
  );
  process.exit(1);
}

const [command, ...args] = serverCommand.trim().split(/\s+/);
const bridge = new StdioBridge(command, args);

try {
  if (toolName === "__LIST_TOOLS__") {
    const tools = await bridge.listTools();
    console.log(JSON.stringify({ tools }));
    process.exit(0);
  }

  if (!argsJson) {
    throw new Error("Missing JSON payload argument");
  }

  const result = await bridge.callTool(toolName, JSON.parse(argsJson) as Record<string, unknown>);
  console.log(JSON.stringify(result));
  process.exit(0);
} catch (error) {
  const message = error instanceof Error ? error.message : String(error);
  console.error(message);
  process.exit(1);
} finally {
  bridge.kill();
}
