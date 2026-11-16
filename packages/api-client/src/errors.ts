// A response outside 2xx. The server's error text is never kept: only the machine-readable code
// (ADR-0006, API layer), which the web app maps to a message.

export interface ApiErrorInit {
  status: number;
  code: string;
  reason?: string | undefined;
  retryAfterSeconds?: number | undefined;
}

export class ApiError extends Error {
  readonly status: number;
  /** `error.code` from the body; `validation_error` for a 422 `{detail}`; `unknown` otherwise. */
  readonly code: string;
  /** `error.reason` (weak password, invalid dataset), when the server sends one. */
  readonly reason: string | undefined;
  /** Whole seconds from `Retry-After`, when present and valid. */
  readonly retryAfterSeconds: number | undefined;

  constructor(init: ApiErrorInit) {
    super(`API error ${String(init.status)} ${init.code}`);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.reason = init.reason;
    this.retryAfterSeconds = init.retryAfterSeconds;
  }
}

/** The user closed the re-authentication dialog, or no dialog was there to ask. */
export class ReauthenticationCancelled extends Error {
  constructor() {
    super("Re-authentication cancelled");
    this.name = "ReauthenticationCancelled";
  }
}

/** The wrapper refused to send a request whose URL is not a plain same-origin API path. */
export class UnsafeRequestUrl extends Error {
  constructor() {
    super("Refused to send a request to an unexpected URL");
    this.name = "UnsafeRequestUrl";
  }
}

/** `GET /session` answered for another user (signed in from another tab); see `onUnauthenticated`. */
export class IdentityChanged extends Error {
  constructor() {
    super("Signed in as another user");
    this.name = "IdentityChanged";
  }
}
