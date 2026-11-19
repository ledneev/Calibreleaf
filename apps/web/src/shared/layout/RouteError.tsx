import { useRouteError } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/**
 * `ErrorBoundary` of the route objects: an error thrown while rendering a page. Only a fixed
 * message through `errorMessage()`, never the error's own text, which may quote data.
 */
export function RouteError() {
  const error = useRouteError();
  return (
    <main className={PAGE_PADDING}>
      <Alert variant="destructive">
        <span>{errorMessage(error)}</span>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => {
            window.location.reload();
          }}
        >
          Reload the page
        </Button>
      </Alert>
    </main>
  );
}
