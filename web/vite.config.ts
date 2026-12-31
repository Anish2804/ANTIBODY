import react from "@vitejs/plugin-react";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";

// The static host sets no headers, so the policy travels in the page.
const POLICY =
  "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'";

/** Adds the content policy and the licence texts of every bundled package. */
function publicSite(): Plugin {
  const packages = new Set<string>();
  return {
    name: "public-site",
    apply: (_, { mode }) => mode === "public",
    transformIndexHtml: () => [
      { tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: POLICY }, injectTo: "head-prepend" },
    ],
    moduleParsed({ id }) {
      const name = /.*node_modules\/((?:@[^/]+\/)?[^/]+)/.exec(id);
      if (name) packages.add(name[0]);
    },
    generateBundle() {
      const texts = [...packages].filter(existsSync).sort().map((folder) => {
        const file = readdirSync(folder).find((f) => /^licen[cs]e/i.test(f));
        if (!file) throw new Error(`${folder} has no licence file`);
        return `${folder.split("node_modules/").pop()}\n\n${readFileSync(`${folder}/${file}`, "utf8")}`;
      });
      this.emitFile({ type: "asset", fileName: "THIRD-PARTY-LICENSES.txt", source: texts.join("\n\n") });
      this.emitFile({ type: "asset", fileName: "LICENSE.txt", source: readFileSync("../LICENSE") });
    },
  };
}

// Relative base: the same build works at a domain root, under a sub-path and behind the API.
export default defineConfig({
  base: "./",
  plugins: [react(), publicSite()],
  worker: { format: "es" },
  server: { port: 5300, proxy: { "/v1": "http://127.0.0.1:8300" } },
  preview: { port: 5301, strictPort: true },
});
