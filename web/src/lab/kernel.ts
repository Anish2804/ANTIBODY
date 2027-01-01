import bytes from "./kernel.wat";

/** The compiled kernel, or null where SIMD is missing. Results are the same, only slower. */
export const compiled = (): Promise<WebAssembly.Module | null> => WebAssembly.compile(bytes).catch(() => null);
