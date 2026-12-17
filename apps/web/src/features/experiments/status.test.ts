import {
  CellOutErrorCode,
  CheckResultOutDetailCode,
  ResultOutEvaluationState,
  ExperimentOutStatus,
  ResultOutErrorCode,
  ResultOutStatus,
} from "api-client";
import {
  CELL_ERROR,
  CHECK_DETAIL,
  EVALUATION,
  EXPERIMENT_STATUS,
  isStoppable,
  isTerminal,
  RESULT_ERROR,
  RESULT_STATUS,
} from "./status";

// The generated constants come from the API's Literal types, which a backend test pins to the
// database's CHECK sets: a new status or code there fails here until it has a text.
test.each([
  ["experiment statuses", EXPERIMENT_STATUS, ExperimentOutStatus],
  ["row statuses", RESULT_STATUS, ResultOutStatus],
  ["row codes", RESULT_ERROR, ResultOutErrorCode],
  ["run codes", CELL_ERROR, CellOutErrorCode],
  ["checks", CHECK_DETAIL, CheckResultOutDetailCode],
  ["evaluations", EVALUATION, ResultOutEvaluationState],
])("every one of the %s has a text", (_name, texts, values) => {
  expect(Object.keys(texts).sort()).toEqual(Object.values(values).sort());
});

test("terminal and stoppable statuses", () => {
  const all = Object.values(ExperimentOutStatus);
  expect(all.filter(isTerminal).sort()).toEqual(
    ["cancelled", "completed", "completed_with_errors", "failed"].sort(),
  );
  expect(all.filter(isStoppable)).toEqual(["queued", "running"]);
  expect(isTerminal(undefined)).toBe(false);
});
