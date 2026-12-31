// Vercel static build: copy the canonical dashboard HTML to dist/index.html,
// replacing the local launcher's __APP_API_PORT__ placeholder with the
// configured API origin (empty = same-origin, proxied by vercel.json rewrites).
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const source = readFileSync(join(root, "core/monitoring/dashboard.html"), "utf-8");
const apiOrigin = process.env.QUANTENGINE_API_ORIGIN || "";
const placeholder = "http://127.0.0.1:__APP_API_PORT__";
if (!source.includes(placeholder)) {
  throw new Error("dashboard API placeholder not found; refusing to build a broken frontend");
}
const output = source.replace(placeholder, apiOrigin);
mkdirSync(join(root, "dist"), { recursive: true });
writeFileSync(join(root, "dist/index.html"), output, "utf-8");
console.log(`Built dist/index.html (api origin: ${apiOrigin || "same-origin via rewrites"})`);
