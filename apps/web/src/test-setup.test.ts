// The two tests run in order: the first leaves state behind, the second sees that
// test-setup.ts removed it.
describe("test setup resets browser state between tests", () => {
  test("a test leaves a theme and a stored value behind", () => {
    localStorage.setItem("leftover", "1");
    document.documentElement.dataset.theme = "dark";
    expect(localStorage.length).toBe(1);
  });

  test("the next test starts with neither", () => {
    expect(localStorage.length).toBe(0);
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });
});
