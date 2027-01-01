/** WebAssembly text, assembled at build time by vite.config.ts. */
declare module "*.wat" {
  const bytes: Uint8Array<ArrayBuffer>;
  export default bytes;
}
