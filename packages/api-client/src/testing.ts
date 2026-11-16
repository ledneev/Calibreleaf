// Test-only entry point (`api-client/testing`). Not exported from the package root, so the
// production bundle never contains a way to wipe the CSRF token, listeners and the dialog.
export { resetFetcherForTests } from "./fetcher";
