/** Shared by Dialog and AlertDialog so both look the same. */
export const overlayClass = "fixed inset-0 z-40 bg-overlay";

export const dialogPanelClass =
  "fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100vh-32px)] w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto rounded-md border border-border bg-card p-6 text-foreground shadow-popover focus:outline-none";
