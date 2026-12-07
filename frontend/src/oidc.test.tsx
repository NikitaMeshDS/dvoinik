// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Login } from "./Account";
import { api } from "./api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function show() {
  return render(<Login onSubmit={() => {}} busy={false} error="" />);
}

it("shows generic SSO only when the server has a complete OIDC configuration", async () => {
  vi.spyOn(api, "request").mockResolvedValue({
    demo_available: false,
    oidc_available: true,
  });
  show();
  const link = await screen.findByRole("link", {
    name: "Войти через корпоративный SSO",
  });
  expect(link.getAttribute("href")).toBe("/api/oidc/start");
});

it("does not suggest SSO or demo when both are disabled", async () => {
  vi.spyOn(api, "request").mockResolvedValue({
    demo_available: false,
    oidc_available: false,
  });
  show();
  await waitFor(() => expect(api.request).toHaveBeenCalled());
  expect(screen.queryByRole("link", { name: /SSO/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /демо/ })).toBeNull();
});
