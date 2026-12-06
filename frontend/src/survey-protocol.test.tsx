// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ValidationPanel from "./features/reports/ValidationPanel";
import type { Experiment } from "./types";
import sample from "../../examples/senior-deposit.demo.json";
import { api } from "./api";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("sends the declared source unchanged to preview and save, locking it while preview exists", async () => {
  const record = structuredClone(sample) as unknown as Experiment;
  const protocol = {
    response_source: "human_reported",
    recruitment: "Опрос в университете",
    assignment: "random_one",
  };
  const saved = {
    ...record,
    validation: {
      created_at: "2026-11-16",
      protocol,
      cells: [],
      result: {
        survey_n: 2,
        matched_cells: 1,
        cells: [],
        mae_conversion: 0,
        spearman_variants: null,
        winner_match: null,
        actual_winners: [],
        predicted_winners: [],
      },
    },
  };
  const calls: unknown[] = [];
  vi.spyOn(api, "request").mockImplementation(
    <T,>(_path: string, method?: string, body?: unknown) => {
      calls.push(body);
      return Promise.resolve(
        method === "PUT"
          ? saved
          : { record: saved, base_validation: null, preview_id: "p" },
      ) as Promise<T>;
    },
  );
  const updated = vi.fn();
  render(
    <ValidationPanel
      record={record}
      catalog={{ scenarios: {}, segments: {} }}
      onUpdated={updated}
      onExport={() => {}}
    />,
  );
  fireEvent.change(screen.getByLabelText("Источник оценок"), {
    target: { value: protocol.response_source },
  });
  fireEvent.click(screen.getByText("Как собраны ответы"));
  fireEvent.change(screen.getByLabelText("Способ набора участников"), {
    target: { value: protocol.recruitment },
  });
  fireEvent.change(screen.getByLabelText("Распределение предложений"), {
    target: { value: protocol.assignment },
  });
  const file = new File(["csv"], "answers.csv");
  Object.defineProperty(file, "text", { value: () => Promise.resolve("csv") });
  await act(async () =>
    fireEvent.change(screen.getByLabelText("CSV живого опроса"), {
      target: { files: [file] },
    }),
  );
  expect(calls[0]).toEqual({ csv: "csv", protocol });
  expect(
    screen.getByText("Ответы людей — по данным исследователя", {
      selector: "dd",
    }),
  ).toBeTruthy();
  expect(
    (screen.getByLabelText("Источник оценок") as HTMLSelectElement).disabled,
  ).toBe(true);
  expect(
    (screen.getByLabelText("Способ набора участников") as HTMLInputElement)
      .disabled,
  ).toBe(true);
  await act(async () =>
    fireEvent.click(screen.getByRole("button", { name: "Сохранить проверку" })),
  );
  expect(calls[1]).toEqual({ csv: "csv", protocol, base_validation: null });
  expect(updated).toHaveBeenCalledWith(saved);
  const upload = screen.getByLabelText("CSV живого опроса") as HTMLInputElement;
  expect(upload.disabled).toBe(false);
});
it("describes unknown provenance in historical survey snapshots", () => {
  const record = {
    ...sample,
    validation: {
      created_at: "2026-11-16",
      cells: [],
      result: {
        survey_n: 2,
        matched_cells: 1,
        cells: [],
        mae_conversion: 0,
        spearman_variants: null,
        winner_match: null,
        actual_winners: [],
        predicted_winners: [],
      },
    },
  } as unknown as Experiment;
  render(
    <ValidationPanel
      record={record}
      catalog={{ scenarios: {}, segments: {} }}
      onUpdated={() => {}}
      onExport={() => {}}
    />,
  );
  expect(
    screen.getByText(/Сведения о сборе ответов не сохранены/),
  ).toBeTruthy();
});

it("keeps source details editable when discarding only the CSV preview", async () => {
  const record = structuredClone(sample) as unknown as Experiment;
  const saved = {
    ...record,
    validation: {
      created_at: "2026-11-16",
      cells: [],
      result: {
        survey_n: 2,
        matched_cells: 1,
        cells: [],
        mae_conversion: 0,
        spearman_variants: null,
        winner_match: null,
        actual_winners: [],
        predicted_winners: [],
      },
    },
  };
  vi.spyOn(api, "request").mockImplementation(
    <T,>() =>
      Promise.resolve({
        record: saved,
        base_validation: null,
        preview_id: "p",
      }) as Promise<T>,
  );
  render(
    <ValidationPanel
      record={record}
      catalog={{ scenarios: {}, segments: {} }}
      onUpdated={() => {}}
      onExport={() => {}}
    />,
  );
  const declaredSource = screen.getByLabelText(
    "Источник оценок",
  ) as HTMLSelectElement;
  fireEvent.change(declaredSource, { target: { value: "human_reported" } });
  fireEvent.click(screen.getByText("Как собраны ответы"));
  fireEvent.change(screen.getByLabelText("Способ набора участников"), {
    target: { value: "Пилот университета" },
  });
  const assignment = screen.getByLabelText(
    "Распределение предложений",
  ) as HTMLSelectElement;
  const timing = screen.getByLabelText(
    "Когда измерили цифровой навык",
  ) as HTMLSelectElement;
  fireEvent.change(assignment, { target: { value: "random_one" } });
  fireEvent.change(timing, { target: { value: "before_assignment" } });
  const file = new File(["csv"], "answers.csv");
  Object.defineProperty(file, "text", { value: () => Promise.resolve("csv") });
  await act(async () =>
    fireEvent.change(screen.getByLabelText("CSV живого опроса"), {
      target: { files: [file] },
    }),
  );
  const upload = screen.getByLabelText("CSV живого опроса") as HTMLInputElement;
  expect(upload.disabled).toBe(true);
  fireEvent.click(
    screen.getByRole("button", { name: "Отменить предпросмотр" }),
  );
  expect(declaredSource.value).toBe("unknown");
  expect(assignment.value).toBe("unknown");
  expect(timing.value).toBe("unknown");
  expect(upload.disabled).toBe(false);
  const source = screen.getByLabelText(
    "Способ набора участников",
  ) as HTMLInputElement;
  expect(source.value).toBe("Пилот университета");
  expect(source.disabled).toBe(false);
});

it("keeps the source on retry and clears it when replacing a failed upload", async () => {
  const record = structuredClone(sample) as unknown as Experiment;
  const request = vi
    .spyOn(api, "request")
    .mockRejectedValue(new Error("invalid csv"));
  render(
    <ValidationPanel
      record={record}
      catalog={{ scenarios: {}, segments: {} }}
      onUpdated={() => {}}
      onExport={() => {}}
    />,
  );
  const source = screen.getByLabelText("Источник оценок") as HTMLSelectElement;
  const upload = screen.getByLabelText("CSV живого опроса");
  for (const read of [
    () => Promise.reject(new Error("read")),
    () => Promise.resolve("csv"),
  ]) {
    fireEvent.change(source, { target: { value: "human_reported" } });
    const file = new File(["csv"], "answers.csv");
    Object.defineProperty(file, "text", { value: read });
    await act(async () =>
      fireEvent.change(upload, { target: { files: [file] } }),
    );
    if (!request.mock.calls.length) expect(source.value).toBe("unknown");
  }
  expect(source.value).toBe("human_reported");
  expect((upload as HTMLInputElement).disabled).toBe(true);
  await act(async () =>
    fireEvent.click(
      screen.getByRole("button", { name: "Повторить предпросмотр" }),
    ),
  );
  expect(request.mock.calls[1][2]).toEqual({
    csv: "csv",
    protocol: { response_source: "human_reported" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Выбрать другой файл" }));
  expect(source.value).toBe("unknown");
  expect((upload as HTMLInputElement).disabled).toBe(false);
});
