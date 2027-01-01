import react from "@vitejs/plugin-react";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";

// The static host sets no headers, so the policy travels in the page.
const POLICY =
  "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' data:; font-src 'self'; connect-src 'self' https://datasets-server.huggingface.co; base-uri 'none'; form-action 'none'";

/** Assembles WebAssembly text, so the repository holds readable source and no binary. */
function wat(): Plugin {
  return {
    name: "wat",
    async transform(source, id) {
      if (!id.endsWith(".wat")) return;
      const { default: wabt } = await import("wabt");
      const module = (await wabt()).parseWat(id, source, { simd: true, bulk_memory: true });
      module.validate();
      const bytes = [...module.toBinary({}).buffer];
      return { code: `export default new Uint8Array(${JSON.stringify(bytes)});`, map: null };
    },
  };
}

/** Adds the licence texts of every bundled package, fonts included, and the public site's policy. */
function publish(): Plugin {
  const packages = new Set<string>();
  let isPublic = false;
  return {
    name: "publish",
    apply: "build",
    configResolved: ({ mode }) => {
      isPublic = mode === "public";
    },
    transformIndexHtml: () => isPublic ? [
      { tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: POLICY }, injectTo: "head-prepend" },
    ] : [],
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
      // onnxruntime-web ships without its licence, and it is loaded by a worker this plugin does not see.
      texts.push(...["onnxruntime.txt", "data-and-models.txt"].map((name) => readFileSync(`notices/${name}`, "utf8")));
      this.emitFile({ type: "asset", fileName: "THIRD-PARTY-LICENSES.txt", source: texts.join("\n\n") });
      this.emitFile({ type: "asset", fileName: "ONNXRUNTIME-THIRD-PARTY.txt", source: readFileSync("notices/onnxruntime-third-party.txt") });
      if (isPublic) this.emitFile({ type: "asset", fileName: "LICENSE.txt", source: readFileSync("../LICENSE") });
    },
  };
}

// Relative base: the same build works at a domain root, under a sub-path and behind the API.
export default defineConfig({
  base: "./",
  plugins: [react(), wat(), publish()],
  worker: { format: "es", plugins: () => [wat()] },
  server: { port: 5300, proxy: { "/v1": "http://127.0.0.1:8300" } },
  preview: { port: 5301, strictPort: true },
});
