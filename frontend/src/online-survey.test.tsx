// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import RespondentSurvey from "./RespondentSurvey";
import OnlineSurvey from "./features/reports/OnlineSurvey";
import { api } from "./api";
import sample from "../../examples/senior-deposit.demo.json";
import type { Experiment } from "./types";

const record = sample as unknown as Experiment;
const token = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ";
const participant = {
  status: "assigned" as const,
  variant: "A",
  text: record.scenario.variants.A,
  question: record.scenario.question,
  terms: "Вклад без автоматического оформления.",
};
const metadata = {
  title: record.scenario.title,
  status: "open" as const,
  segments: [{ id: "senior", name: "Пенсионеры 60+" }],
  ask_digital_skill: true,
  digital_skills: [{ id: "assisted", name: "С помощью других людей" }],
  participant: null,
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows only the assigned offer and completes the respondent flow", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockImplementation(<T,>(path: string) => {
      if (path === "/public/surveys/" + token)
        return Promise.resolve({ ...metadata, participant: null } as T);
      if (path.endsWith("/start")) return Promise.resolve({ participant } as T);
      if (path.endsWith("/answer"))
        return Promise.resolve({
          participant: { ...participant, status: "completed", decision: 1 },
        } as T);
      return Promise.reject(new Error("Unexpected request")) as Promise<T>;
    });
  render(<RespondentSurvey token={token} />);
  await screen.findByRole("heading", { name: record.scenario.title });
  fireEvent.change(screen.getByLabelText("Ваша группа"), {
    target: { value: "senior" },
  });
  fireEvent.change(
    screen.getByLabelText(/Как вы пользуетесь мобильным банком/),
    {
      target: { value: "assisted" },
    },
  );
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(
    screen.getByRole("button", { name: "Перейти к предложению" }),
  );
  await screen.findByRole("heading", { name: "Оцените одно предложение" });
  expect(screen.getByText(record.scenario.variants.A)).toBeTruthy();
  expect(screen.queryByText(record.scenario.variants.B)).toBeNull();
  expect(screen.queryByText(/Лидер симуляции/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Да" }));
  await screen.findByRole("heading", { name: "Спасибо, ответ сохранён" });
  expect(request).toHaveBeenCalledWith(
    `/public/surveys/${token}/start`,
    "POST",
    { segment: "senior", digital_skill: "assisted" },
  );
  expect(request).toHaveBeenCalledWith(
    `/public/surveys/${token}/answer`,
    "POST",
    { decision: 1 },
  );
});

it("does not allow a new response to a closed survey", async () => {
  vi.spyOn(api, "request").mockImplementation(<T,>() =>
    Promise.resolve({ ...metadata, status: "closed" } as T),
  );
  render(<RespondentSurvey token={token} />);
  await screen.findByText(/Набор завершён/);
  expect(
    screen.queryByRole("button", { name: "Перейти к предложению" }),
  ).toBeNull();
});

it("creates a survey link and sends answers through the existing preview", async () => {
  const survey = {
    id: "s1",
    title: record.scenario.title,
    status: "open",
    url: "/#/survey/" + token,
    recruitment: "Добровольный набор",
    started: 2,
    answered: 1,
    variants: { A: { started: 1, answered: 1 } },
  };
  let listed = false;
  vi.spyOn(api, "request").mockImplementation(
    <T,>(path: string, method = "GET") => {
      if (path.endsWith("/surveys") && method === "GET")
        return Promise.resolve({ surveys: listed ? [survey] : [] } as T);
      if (path.endsWith("/surveys") && method === "POST") {
        listed = true;
        return Promise.resolve(survey as T);
      }
      if (path.endsWith("/sync"))
        return Promise.resolve({
          csv: "segment,variant,decision\nsenior,A,1\n",
          protocol: {
            response_source: "human_reported",
            assignment: "random_one",
          },
          answered: 1,
        } as T);
      return Promise.reject(
        new Error("Unexpected request: " + path),
      ) as Promise<T>;
    },
  );
  const onSync = vi.fn(() => Promise.resolve());
  render(<OnlineSurvey record={record} onSync={onSync} />);
  await screen.findByRole("button", { name: "Создать ссылку на опрос" });
  fireEvent.change(screen.getByLabelText("Как и кого планируете набирать"), {
    target: { value: "Добровольный набор" },
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole("button", { name: "Создать ссылку на опрос" }),
    );
  });
  await screen.findByDisplayValue(window.location.origin + survey.url);
  expect(screen.getByText("Ответы по вариантам")).toBeTruthy();
  expect(screen.getByText("Вариант A")).toBeTruthy();
  expect(screen.getByText("1 завершённых · 1 начали")).toBeTruthy();
  expect(screen.getByText(/Чтобы увидеть ответы в результатах/)).toBeTruthy();
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Сопоставить ответы" }));
  });
  expect(onSync).toHaveBeenCalledWith(
    "segment,variant,decision\nsenior,A,1\n",
    { response_source: "human_reported", assignment: "random_one" },
  );
});
