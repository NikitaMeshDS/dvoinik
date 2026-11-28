import type { SurveyProtocol } from "../../types";

export const SURVEY_SOURCES = {
  unknown: "Источник не указан",
  human_reported: "Ответы людей — по данным исследователя",
  test_data: "Тестовые данные",
} as const;

export function surveySourceLabel(protocol?: SurveyProtocol) {
  return SURVEY_SOURCES[protocol?.response_source ?? "unknown"];
}
