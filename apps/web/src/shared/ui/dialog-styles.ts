/** Shared by Dialog and AlertDialog so both look the same. */
export const overlayClass = "fixed inset-0 z-40 bg-overlay";

/**
 * Inset 16 px from the sides and anchored near the top (12% below md, 16% from md), so a
 * password field and the buttons stay above a phone's keyboard without JS (mobile design 3f).
 * `mx-auto` centers the panel once its max width is narrower than the screen.
 */
export const dialogPanelClass =
  "fixed inset-x-4 top-[12dvh] z-50 mx-auto flex max-h-[calc(88dvh-16px)] flex-col gap-4 overflow-y-auto rounded-md border border-border bg-card p-6 text-foreground shadow-popover focus:outline-none md:top-[16dvh] md:max-h-[calc(84dvh-16px)]";

/** A dialog opened over another one sits 28 px lower, so the edge of the one behind shows. */
export const stackedPanelClass =
  "top-[calc(12dvh+28px)] max-h-[calc(88dvh-44px)] md:top-[calc(16dvh+28px)] md:max-h-[calc(84dvh-44px)]";

/** Buttons stack full width below md with the primary on top; a right-aligned row from md. */
export const footerClass =
  "flex flex-col-reverse gap-2 *:w-full md:flex-row md:flex-wrap md:items-center md:justify-end md:*:w-auto";
