import test from "node:test";
import assert from "node:assert/strict";
import { QueryObserver } from "@tanstack/react-query";
import { setImmediate as nextTurn } from "node:timers/promises";
import { createAuthApp, apiResponse, deferred } from "./vite-ssr.mjs";

for (const logoutFirst of [true, false]) {
  test(`account replacement clears private query data (logout first: ${logoutFirst})`, async (t) => {
    const { store, load } = await createAuthApp(t);
    const { queryClient } = await load("/src/stores/queryClient.ts");
    t.after(() => queryClient.clear());
    await store.getState().login("A", "synthetic");
    queryClient.setQueryData(["students"], [{ student_id: "private-A" }]);
    if (logoutFirst) {
      store.getState().logout();
      assert.equal(queryClient.getQueryData(["students"]), undefined);
    }
    await store.getState().login("B", "synthetic");
    const observer = new QueryObserver(queryClient, {
      queryKey: ["students"],
      queryFn: async () => { throw new Error("403 Forbidden"); },
      retry: false,
    });
    assert.equal(observer.getCurrentResult().data, undefined);
    await observer.refetch();
    assert.equal(observer.getCurrentResult().data, undefined);
    assert.equal(observer.getCurrentResult().isError, true);
    observer.destroy();
  });
}

test("an earlier account's in-flight result cannot repopulate the cache after login", async (t) => {
  const { store, apiClient, adapter, load } = await createAuthApp(t);
  const { queryClient } = await load("/src/stores/queryClient.ts");
  t.after(() => queryClient.clear());
  await store.getState().login("A", "synthetic");
  const entered = deferred();
  const reply = deferred();
  apiClient.defaults.adapter = (config) => {
    if (config.url === "/private-report") { entered.resolve(config); return reply.promise; }
    return adapter(config);
  };
  const oldQuery = queryClient.fetchQuery({
    queryKey: ["project-report", "project-A"],
    queryFn: async () => (await apiClient.get("/private-report")).data.data,
  }).catch((error) => error);
  const config = await entered.promise;
  store.getState().logout();
  await store.getState().login("B", "synthetic");
  reply.resolve(apiResponse(config, { student_id: "private-A" }));
  await oldQuery;
  await nextTurn();
  assert.equal(queryClient.getQueryData(["project-report", "project-A"]), undefined);
});
