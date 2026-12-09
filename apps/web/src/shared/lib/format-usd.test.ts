import { usd } from "./format-usd";

it.each([
  ["0E-12", "$0.00"],
  ["-0.00", "$0.00"],
  ["0.000001725000", "$0.000001725"],
  ["1E-12", "$0.000000000001"],
  ["-5.000003E-1", "−$0.5000003"],
  ["999999999999.999999999999", "$999999999999.999999999999"],
  ["1E+3", "$1000.00"],
  [null, "Unavailable"],
  [undefined, "Unavailable"],
  ["1E+99999", "Unavailable"],
])("formats %s without losing digits", (value, expected) => {
  expect(usd(value)).toBe(expected);
});
