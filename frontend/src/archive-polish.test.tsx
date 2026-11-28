// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import Library, { INITIAL_LIBRARY } from "./Library";
import type { Experiment } from "./types";
import sample from "../../examples/senior-deposit.demo.json";
const parent = {
  ...sample,
  id: "parent",
  scenario: { ...sample.scenario, title: "Исходный вклад" },
} as unknown as Experiment;
const child: Experiment = {
  ...parent,
  id: "child",
  scenario: {
    ...parent.scenario,
    title: "Итерация вклада",
    origin: { kind: "iteration", record_id: "parent", title: "Исходный вклад" },
  },
};
function show(records: Experiment[]) {
  const onOpen = vi.fn();
  render(
    <Library
      records={records}
      state={INITIAL_LIBRARY}
      onState={() => {}}
      onNew={() => {}}
      onOpen={onOpen}
      onImport={() => {}}
      onSample={() => {}}
      onCompare={() => {}}
      pending={new Set()}
    />,
  );
  return onOpen;
}
afterEach(cleanup);
it("opens a child's source separately from its report and shows real related run count", () => {
  const open = show([parent, child]);
  const source = screen.getByRole("button", {
    name: "Исходное исследование — Исходный вклад",
  });
  expect(source.parentElement?.closest("button")).toBeNull();
  fireEvent.click(source);
  expect(open).toHaveBeenLastCalledWith("parent");
  expect(screen.getByText("1 связанный запуск")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /^Итерация вклада/ }));
  expect(open).toHaveBeenLastCalledWith("child");
});
it("keeps the child accessible when its source is absent without offering a broken source action", () => {
  show([child]);
  expect(
    screen.queryByRole("button", { name: /Исходное исследование —/ }),
  ).toBeNull();
  expect(screen.getByText(/Источник недоступен в архиве/)).toBeTruthy();
  expect(screen.getByRole("button", { name: /^Итерация вклада/ })).toBeTruthy();
});

it.each([
  [
    "missing_variants",
    "Не все предложения оценены",
    "test_data",
    "Тестовые данные",
  ],
  [
    "different_mix",
    "Состав групп различается",
    "human_reported",
    "Ответы людей — по данным исследователя",
  ],
  [undefined, "Опрос загружен", undefined, "Источник не указан"],
] as const)(
  "shows the survey status for %s before opening the report",
  (reason, label, source, sourceLabel) => {
    const open = show([
      {
        ...parent,
        mock: false,
        validation: {
          protocol: source ? { response_source: source } : undefined,
          created_at: parent.created_at,
          cells: [],
          result: {
            ranking_unavailable: reason,
            mae_conversion: 0.1,
            spearman_variants: null,
            winner_match: null,
            survey_n: 12,
            matched_cells: 1,
            cells: [],
            actual_winners: [],
            predicted_winners: [],
          },
        },
      },
    ]);
    const row = within(screen.getByRole("button", { name: /^Исходный вклад/ }));
    expect(row.getByText(label)).toBeTruthy();
    expect(row.getByText(sourceLabel)).toBeTruthy();
    expect(
      row.getByRole("img", { name: /^Доли согласий в симуляции:/ }),
    ).toBeTruthy();
    expect(
      screen.getByText("Исследований с загруженным опросом: 1"),
    ).toBeTruthy();
    expect(screen.getByText(/Загрузка опроса сама по себе/)).toBeTruthy();
    const link = screen.getByRole("button", {
      name: `${reason ? "Проверить ограничения опроса" : "Посмотреть расхождения"} — Исходный вклад`,
    });
    fireEvent.click(link);
    expect(open).toHaveBeenLastCalledWith("parent", "validation");
  },
);
