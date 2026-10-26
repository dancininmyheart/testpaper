import { create } from "zustand";
import { apiClient, configureAuth } from "../api/client";
import { clearSessionQueries } from "./queryClient";

interface AuthState {
  token: string | null;
  user: { id: number; username: string; role: string } | null;
  initialized: boolean;
  authEpoch: number;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  init: () => void;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  token: null,
  user: null,
  initialized: false,
  authEpoch: 0,

  login: async (username: string, password: string) => {
    const authEpoch = get().authEpoch + 1;
    set({ authEpoch });
    const resp = await apiClient.post("/auth/login", { username, password }).catch((error: unknown) => {
      if (get().authEpoch === authEpoch && !get().initialized) get().logout();
      throw error;
    });
    const { token, user } = resp.data.data;
    if (get().authEpoch !== authEpoch) {
      // A superseded login must not leave its new server session active.
      apiClient.post("/auth/logout", undefined, { headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
      throw new Error("登录状态已变更，请重新登录");
    }
    clearSessionQueries();
    localStorage.setItem("token", token);
    set({ token, user, initialized: true });
  },

  logout: () => {
    const token = get().token;
    if (token) {
      apiClient.post("/auth/logout", undefined, { headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
    }
    clearSessionQueries();
    localStorage.removeItem("token");
    set({ token: null, user: null, initialized: true, authEpoch: get().authEpoch + 1 });
  },

  init: async () => {
    clearSessionQueries();
    const authEpoch = get().authEpoch + 1;
    const token = localStorage.getItem("token");
    if (token) {
      set({ token, user: null, initialized: false, authEpoch });
      try {
        const resp = await apiClient.get("/auth/me");
        if (get().authEpoch === authEpoch) set({ user: resp.data.data, initialized: true });
      } catch {
        if (get().authEpoch === authEpoch) get().logout();
      }
    } else {
      set({ token: null, user: null, initialized: true, authEpoch });
    }
  },
}));

// Read the current generation at dispatch time, including before initialization.
configureAuth(
  () => useAuthStore.getState(),
  (authEpoch) => {
    if (useAuthStore.getState().authEpoch === authEpoch) useAuthStore.getState().logout();
  },
);
