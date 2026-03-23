import path from "path";
import { existsSync } from "fs";
import { afterEach, describe, expect, it } from "vitest";
import { fileURLToPath } from "url";

import { StdioBridge } from "../src/stdio-bridge.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, "..", "..");
const mathServerPath = path.resolve(projectRoot, "servers", "math-mcp", "build", "index.js");
const hasMathServer = existsSync(mathServerPath);

const activeBridges: StdioBridge[] = [];

afterEach(() => {
  while (activeBridges.length > 0) {
    const bridge = activeBridges.pop();
    bridge?.kill();
  }
});

const describeMath = hasMathServer ? describe : describe.skip;

describeMath("StdioBridge against math-mcp", () => {
  it("listTools includes add", async () => {
    const bridge = new StdioBridge("node", [mathServerPath]);
    activeBridges.push(bridge);

    const tools = await bridge.listTools();
    expect(tools).toContain("add");
  });

  it("callTool add returns content containing 100", async () => {
    const bridge = new StdioBridge("node", [mathServerPath]);
    activeBridges.push(bridge);

    const response = await bridge.callTool("add", { firstNumber: 42, secondNumber: 58 });
    expect(response.error).toBeUndefined();
    expect(JSON.stringify(response.result ?? {})).toContain("100");
  });

  it("unknown tool throws", async () => {
    const bridge = new StdioBridge("node", [mathServerPath]);
    activeBridges.push(bridge);

    await expect(
      bridge.callTool("definitely_not_a_tool", { anything: true }),
    ).rejects.toThrowError(/not found/i);
  });

  it("kill then ensureReady respawns child", async () => {
    const bridge = new StdioBridge("node", [mathServerPath]);
    activeBridges.push(bridge);

    const firstTools = await bridge.listTools();
    expect(firstTools).toContain("add");

    bridge.kill();
    await bridge.ensureReady();

    const secondTools = await bridge.listTools();
    expect(secondTools).toContain("add");
  });
});

describe("StdioBridge timeout behavior", () => {
  it("initialize times out for non-responsive child", async () => {
    const hangingServerPath = path.resolve(__dirname, "fixtures", "hanging-server.js");
    const bridge = new StdioBridge("node", [hangingServerPath], 500, 200);
    activeBridges.push(bridge);

    await expect(bridge.ensureReady()).rejects.toThrowError(/timed out/i);
  });
});
