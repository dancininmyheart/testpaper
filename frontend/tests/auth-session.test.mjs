import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate as nextTurn } from "node:timers/promises";
import { createAuthApp, apiResponse, deferred, unauthorized } from "./vite-ssr.mjs";

test("logout revokes the captured session while immediately clearing local identity", async (t) => {
  const { store, apiClient, adapter, sessions, storage } = await createAuthApp(t);
  await store.getState().login("A", "synthetic");
  const token = store.getState().token;
  const sent = deferred();
  apiClient.defaults.adapter = async (config) => {
    const result = await adapter(config);
    if (config.url === "/auth/logout") sent.resolve(config);
    return result;
  };
  store.getState().logout();
  assert.equal(store.getState().token, null);
  assert.equal(storage.getItem("token"), null);
  await nextTurn();
  assert.equal(sessions.has(token), false);
  assert.equal((await sent.promise).headers.Authorization, `Bearer ${token}`);
});

test("an old request's 401 cannot sign out a newer session", async (t) => {
  const { store, apiClient, adapter } = await createAuthApp(t);
  await store.getState().login("A", "synthetic");
  const entered = deferred();
  const reply = deferred();
  apiClient.defaults.adapter = async (config) => {
    if (config.url === "/delayed") { entered.resolve(config); return reply.promise; }
    return adapter(config);
  };
  const oldRequest = apiClient.get("/delayed").catch((error) => error);
  const oldConfig = await entered.promise;
  store.getState().logout();
  await store.getState().login("B", "synthetic");
  reply.reject(unauthorized(oldConfig));
  await oldRequest;
  assert.equal(store.getState().user?.username, "B");
  assert.equal(store.getState().token, "synthetic-B");
});

for (const result of ["success", "failure"]) {
  test(`a previous init ${result} cannot replace the new account`, async (t) => {
    const { store, apiClient, adapter, storage } = await createAuthApp(t);
    storage.setItem("token", "synthetic-A");
    const entered = deferred();
    const reply = deferred();
    apiClient.defaults.adapter = async (config) => {
      if (config.url === "/auth/me") { entered.resolve(config); return reply.promise; }
      return adapter(config);
    };
    store.getState().init();
    const config = await entered.promise;
    await store.getState().login("B", "synthetic");
    if (result === "success") reply.resolve(apiResponse(config, { id: 1, username: "A", role: "teacher" }));
    else reply.reject(unauthorized(config));
    await nextTurn();
    assert.equal(store.getState().user?.username, "B");
    assert.equal(storage.getItem("token"), "synthetic-B");
  });
}

test("initialization keeps protected pages closed until user validation completes", async (t) => {
  const { store, apiClient, storage } = await createAuthApp(t);
  storage.setItem("token", "synthetic-A");
  const entered = deferred();
  const reply = deferred();
  apiClient.defaults.adapter = (config) => { entered.resolve(config); return reply.promise; };
  store.getState().init();
  const config = await entered.promise;
  assert.equal(store.getState().initialized, false);
  reply.resolve(apiResponse(config, { id: 1, username: "A", role: "teacher" }));
  await nextTurn();
  assert.equal(store.getState().initialized, true);
  assert.equal(store.getState().user?.username, "A");
});

for (const nextAction of ["logout", "login"]) {
  test(`a pending login cannot replace a later ${nextAction}`, async (t) => {
    const { store, apiClient, adapter, storage } = await createAuthApp(t);
    const entered = deferred();
    const reply = deferred();
    apiClient.defaults.adapter = async (config) => {
      if (config.url === "/auth/login" && JSON.parse(config.data).username === "A") {
        entered.resolve(config);
        return reply.promise;
      }
      return adapter(config);
    };
    const oldLogin = store.getState().login("A", "synthetic").catch((error) => error);
    const config = await entered.promise;
    if (nextAction === "logout") store.getState().logout();
    else await store.getState().login("B", "synthetic");
    reply.resolve(apiResponse(config, { token: "synthetic-A", user: { id: 1, username: "A", role: "teacher" } }));
    const result = await oldLogin;
    assert.ok(result instanceof Error, "the superseded caller must not navigate as a successful login");
    assert.equal(storage.getItem("token"), nextAction === "login" ? "synthetic-B" : null);
  });
}

test("a current authenticated 401 clears the current session", async (t) => {
  const { store, apiClient, storage } = await createAuthApp(t);
  await store.getState().login("A", "synthetic");
  apiClient.defaults.adapter = async (config) => { throw unauthorized(config); };
  await assert.rejects(apiClient.get("/protected"));
  assert.equal(store.getState().token, null);
  assert.equal(storage.getItem("token"), null);
});

test("a failed login superseding initialization does not leave an unvalidated token or loading screen", async (t) => {
  const { store, apiClient, storage } = await createAuthApp(t);
  storage.setItem("token", "synthetic-A");
  const entered = deferred();
  const reply = deferred();
  apiClient.defaults.adapter = async (config) => {
    if (config.url === "/auth/me") { entered.resolve(config); return reply.promise; }
    throw unauthorized(config);
  };
  store.getState().init();
  const config = await entered.promise;
  await assert.rejects(store.getState().login("B", "wrong"));
  reply.resolve(apiResponse(config, { id: 1, username: "A", role: "teacher" }));
  await nextTurn();
  assert.equal(store.getState().initialized, true);
  assert.equal(store.getState().token, null);
  assert.equal(storage.getItem("token"), null);
});
