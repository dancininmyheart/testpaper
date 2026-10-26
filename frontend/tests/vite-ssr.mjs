import { createServer } from "vite";
import { fileURLToPath } from "node:url";

export async function createTestApp(t) {
  const previousStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  };
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  const server = await createServer({
    root: fileURLToPath(new URL("../", import.meta.url)),
    configFile: false,
    logLevel: "silent",
    server: { middlewareMode: true, watch: null },
    appType: "custom",
    optimizeDeps: { noDiscovery: true, include: [] },
  });
  t.after(async () => {
    await server.close();
    if (previousStorage) Object.defineProperty(globalThis, "localStorage", previousStorage);
    else delete globalThis.localStorage;
  });
  return { load: (path) => server.ssrLoadModule(path), storage };
}

export function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

export function apiResponse(config, data) {
  return { data: { ok: true, data }, status: 200, statusText: "OK", headers: {}, config };
}

export function unauthorized(config) {
  return Object.assign(new Error("Unauthorized"), {
    config,
    response: { status: 401, data: { ok: false, error: { code: "UNAUTHORIZED", message: "Unauthorized" } }, config },
  });
}

export async function createAuthApp(t) {
  const app = await createTestApp(t);
  const { apiClient } = await app.load("/src/api/client.ts");
  const { useAuthStore } = await app.load("/src/stores/authStore.ts");
  const sessions = new Map();
  const requests = [];
  const adapter = async (config) => {
    requests.push(config);
    if (config.url === "/auth/login") {
      const { username } = JSON.parse(config.data);
      const token = `synthetic-${username}`;
      const user = { id: username === "A" ? 1 : 2, username, role: "teacher" };
      sessions.set(token, user);
      return apiResponse(config, { token, user });
    }
    const token = String(config.headers.Authorization ?? "").replace(/^Bearer /, "");
    if (!sessions.has(token)) throw unauthorized(config);
    if (config.url === "/auth/logout") {
      sessions.delete(token);
      return apiResponse(config, { ok: true });
    }
    return apiResponse(config, sessions.get(token));
  };
  apiClient.defaults.adapter = adapter;
  return { ...app, apiClient, store: useAuthStore, adapter, requests, sessions };
}
