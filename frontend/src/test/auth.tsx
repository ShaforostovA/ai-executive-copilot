import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { AuthContext } from "../auth/AuthContext";

export function createAuthValue() {
  return {
    user: { user_id: "owner-1", organization_id: "tenant-1", organization_slug: "demo", email: "demo@example.test" },
    loading: false,
    error: null,
    login: vi.fn(),
    logout: vi.fn(),
    expireSession: vi.fn(),
  };
}

export function withAuth(authValue: ReturnType<typeof createAuthValue>, initialEntries: string[] = ["/"]) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <AuthContext.Provider value={authValue}>
        <MemoryRouter initialEntries={initialEntries}>{children}</MemoryRouter>
      </AuthContext.Provider>
    );
  };
}
