import type { KeyboardEvent, PointerEvent } from "react";

/** The keys that open a menu from its trigger (Radix: Enter, Space, ArrowDown; ArrowUp too). */
const OPENING_KEYS = new Set(["Enter", " ", "ArrowDown", "ArrowUp"]);

/**
 * Handlers for a DropdownMenuTrigger whose action is running (a `busy` button inside it). Radix
 * opens the menu on pointerdown and on those keys, not on click, so `busy` alone (which ignores
 * clicks) would let the menu open again and send the action twice. Only those events are blocked:
 * Tab and every other key still work, so focus can leave the trigger. Radix skips its own handler
 * when ours called preventDefault (composeEventHandlers, source-confirmed, undocumented).
 */
export function blockOpeningWhile(busy: boolean) {
  return {
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      if (busy) event.preventDefault();
    },
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      if (busy && OPENING_KEYS.has(event.key)) event.preventDefault();
    },
  };
}
