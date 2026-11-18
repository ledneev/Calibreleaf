/**
 * `onOpenChange` for a dialog that must stay open while its request is on its way: Escape, the
 * close button, Cancel and outside clicks all ask Radix to close through it, and while `busy` the
 * request to close is ignored. Its answer (a link shown once, a refusal's text) then still lands
 * in an open dialog (security review INFO-1 of PR-2b-2b). The dialog must be controlled (`open`).
 */
export function closeUnlessBusy(busy: boolean, onClose: () => void): (open: boolean) => void {
  return (open) => {
    if (!open && !busy) onClose();
  };
}
