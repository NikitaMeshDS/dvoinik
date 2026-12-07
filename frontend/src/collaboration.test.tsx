// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import SharingPanel from "./features/reports/SharingPanel";
import AudiencePresets from "./features/composer/AudiencePresets";
import ValidationPanel from "./features/reports/ValidationPanel";
import { api } from "./api";
import sample from "../../examples/senior-deposit.demo.json";
import type { Experiment } from "./types";

const record = sample as unknown as Experiment;
const manager = {
  id: "u1",
  username: "manager",
  name: "Руководитель",
  role: "manager" as const,
};
const preset = {
  id: "a1",
  name: "Пилот 60+",
  version: 1,
  population: { senior: 1 },
  calibration_note: "Экспертная смесь для пилота",
  calibration_status: "researcher_note" as const,
  created_at: "2026-01-01T12:00:00+03:00",
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("loads sharing only on disclosure and grants read access by username", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockImplementation(<T,>(path: string, method = "GET") => {
      if (path === "/experiments/r1/shares" && method === "GET")
        return Promise.resolve({ shared_with: [] } as T);
      if (path === "/experiments/r1/shares" && method === "POST")
        return Promise.resolve({ shared_with: [manager] } as T);
      return Promise.reject(new Error("Unexpected request")) as Promise<T>;
    });
  render(<SharingPanel recordId="r1" />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Поделиться с командой"));
  fireEvent.change(await screen.findByLabelText("Логин коллеги"), {
    target: { value: "manager" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "Выдать доступ для чтения" }),
  );
  await screen.findByText(
    "Доступ выдан только для чтения, сравнения и экспорта.",
  );
  expect(request).toHaveBeenCalledWith("/experiments/r1/shares", "POST", {
    username: "manager",
  });
  expect(screen.getByText("Руководитель")).toBeTruthy();
});

it("applies and saves versioned mixes of known segments", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockImplementation(<T,>(path: string, method = "GET") => {
      if (path === "/audiences" && method === "GET")
        return Promise.resolve({ audiences: [preset] } as T);
      if (path === "/audiences" && method === "POST")
        return Promise.resolve({ ...preset, id: "a2", version: 2 } as T);
      return Promise.reject(new Error("Unexpected request")) as Promise<T>;
    });
  const onApply = vi.fn();
  render(
    <AudiencePresets
      weights={{ senior: 60, student_msk: 40 }}
      onApply={onApply}
    />,
  );
  fireEvent.change(await screen.findByLabelText("Сохранённая аудитория"), {
    target: { value: "a1" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Применить состав" }));
  expect(onApply).toHaveBeenCalledWith({ senior: 100 });
  fireEvent.change(screen.getByLabelText("Название текущего состава"), {
    target: { value: "Пилот 60+" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "Сохранить новую версию" }),
  );
  await screen.findByText(/Сохранена версия 2/);
  expect(request).toHaveBeenCalledWith("/audiences", "POST", {
    name: "Пилот 60+",
    population: { senior: 60, student_msk: 40 },
    calibration_note: "",
  });
});

it("keeps validation read-only while retaining saved metrics and exports", () => {
  render(
    <ValidationPanel
      record={record}
      catalog={{ scenarios: {}, segments: {} }}
      onUpdated={vi.fn()}
      onExport={vi.fn()}
      readOnly
    />,
  );
  expect(
    screen.getByRole("heading", { name: "Сохранённая проверка" }),
  ).toBeTruthy();
  expect(screen.queryByLabelText("CSV живого опроса")).toBeNull();
  expect(screen.queryByText("Настроить онлайн-опрос по ссылке")).toBeNull();
  expect(
    screen.getByText(
      "Живая проверка ещё не сохранена владельцем исследования.",
    ),
  ).toBeTruthy();
});
