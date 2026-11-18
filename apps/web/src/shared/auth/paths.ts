/** The sign-in page. Shared: pages outside the auth feature (account) leave for it too. */
export const SIGN_IN_PATH = "/sign-in";

/**
 * The invitation page: its token comes in the URL fragment, never in the path (re-review I2).
 * Shared: the members page checks the links it shows against it.
 */
export const INVITE_PATH = "/invite";
