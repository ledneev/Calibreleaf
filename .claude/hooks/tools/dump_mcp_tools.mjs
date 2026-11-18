// Print the tool list of a pinned @playwright/mcp version as stable JSON.
//
//   node .claude/hooks/tools/dump_mcp_tools.mjs 0.0.85 > .claude/hooks/testdata/playwright-mcp-0.0.85-tools.json
//
// guard.py pre-mcp classifies every tool and parameter of this snapshot; test_guard_mcp.py
// fails when the table and the snapshot differ. Re-run it on every version bump.
// No dependencies: a minimal MCP client over stdio (newline-delimited JSON-RPC).
import { spawn } from "node:child_process";

const version = process.argv[2];
if (!/^\d+\.\d+\.\d+$/.test(version ?? "")) {
  console.error("usage: node dump_mcp_tools.mjs <exact version, e.g. 0.0.85>");
  process.exit(1);
}

// The browser is never launched: only initialize and tools/list are sent.
// On Windows npx is npx.cmd, which Node cannot spawn without a shell; the arguments are fixed
// and the version is validated above, so cmd.exe receives nothing from outside.
const npxArgs = ["-y", `@playwright/mcp@${version}`, "--isolated", "--headless"];
const [command, args] =
  process.platform === "win32" ? ["cmd.exe", ["/d", "/c", "npx", ...npxArgs]] : ["npx", npxArgs];
const child = spawn(command, args, { stdio: ["pipe", "pipe", "inherit"] });
const pending = new Map();
let buffer = "";
let nextId = 1;
child.stdout.on("data", (chunk) => {
  buffer += chunk;
  let newline;
  while ((newline = buffer.indexOf("\n")) >= 0) {
    const line = buffer.slice(0, newline).trim();
    buffer = buffer.slice(newline + 1);
    if (!line) continue;
    const message = JSON.parse(line);
    pending.get(message.id)?.(message);
  }
});
const request = (method, params) =>
  new Promise((resolve) => {
    const id = nextId++;
    pending.set(id, resolve);
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
  });

const init = await request("initialize", {
  protocolVersion: "2025-06-18",
  capabilities: {},
  clientInfo: { name: "dump_mcp_tools", version: "1" },
});
child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
const list = await request("tools/list", {});
child.stdin.end();

const tools = list.result.tools
  .map(({ name, description, inputSchema }) => ({ name, description, inputSchema }))
  .sort((a, b) => a.name.localeCompare(b.name));
const out = { package: `@playwright/mcp@${version}`, server: init.result.serverInfo, tools };
process.stdout.write(JSON.stringify(out, null, 2) + "\n");
