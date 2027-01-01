/** Finished experiments, kept in this browser only. Reports omit the data unless asked for. */
export interface Saved { id: string; at: string; name: string; outcome: string; accuracy: [number, number]; report: Record<string, unknown> }

const DATABASE = "antibody";
const STORE = "experiments";
const KEPT = 50;

function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: "id" });
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("no storage"));
  });
}

async function run<T>(mode: IDBTransactionMode, work: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await database();
  try {
    return await new Promise<T>((resolve, reject) => {
      const request = work(db.transaction(STORE, mode).objectStore(STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error("storage failed"));
    });
  } finally {
    db.close();
  }
}

export const list = async (): Promise<Saved[]> =>
  (await run("readonly", (s) => s.getAll() as IDBRequest<Saved[]>)).sort((a, b) => b.at.localeCompare(a.at));
export const forget = (id: string) => run("readwrite", (s) => s.delete(id));
export const forgetAll = () => run("readwrite", (s) => s.clear());
export async function save(item: Saved): Promise<void> {
  await run("readwrite", (s) => s.put(item));
  for (const old of (await list()).slice(KEPT)) await forget(old.id);
}
