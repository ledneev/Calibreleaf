import { ApiError, type InvitationPreview, previewInvitation } from "api-client";
import { useCallback, useEffect, useRef, useState } from "react";

export type PreviewState =
  | { status: "loading" }
  | { status: "ready"; preview: InvitationPreview }
  | { status: "invalid" }
  | { status: "error"; error: unknown };

/**
 * `POST /api/invitations/preview`, called directly and kept in this component's state: a
 * mutation hook would keep the token in the mutation cache for as long as the page is mounted
 * (fact check of plan v2, 8). One request per page, also in StrictMode (the second run of the
 * effect finds it started); a retry asks again and only the latest answer counts.
 *
 * Every unknown, used, revoked or expired token is the same 404; a token the API cannot even
 * take (longer than its limit) is a 422. Both mean "this link is not valid".
 */
export function useInvitationPreview(token: string | null) {
  const [state, setState] = useState<PreviewState>(
    token === null ? { status: "invalid" } : { status: "loading" },
  );
  const latest = useRef(0);
  const started = useRef(false);

  const request = useCallback(() => {
    if (token === null) return;
    latest.current += 1;
    const id = latest.current;
    previewInvitation({ token }).then(
      (preview) => {
        if (latest.current === id) setState({ status: "ready", preview });
      },
      (error: unknown) => {
        if (latest.current !== id) return;
        const invalid = error instanceof ApiError && (error.status === 404 || error.status === 422);
        setState(invalid ? { status: "invalid" } : { status: "error", error });
      },
    );
  }, [token]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    request();
  }, [request]);

  const retry = useCallback(() => {
    setState({ status: "loading" });
    request();
  }, [request]);

  /** An accept answered 404: the link stopped being valid while the page was open. */
  const markInvalid = useCallback(() => {
    latest.current += 1;
    setState({ status: "invalid" });
  }, []);

  return { state, retry, markInvalid };
}
