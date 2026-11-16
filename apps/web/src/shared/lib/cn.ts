import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// tailwind-merge must know the custom theme: otherwise "text-label" (a font size) looks
// like a text color and is dropped next to "text-foreground".
const merge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["overline", "caption", "label", "body", "title", "headline", "display"],
      radius: ["sm", "md"],
      shadow: ["popover"],
    },
  },
});

/** Joins class names and lets later Tailwind classes override earlier ones. */
export function cn(...inputs: ClassValue[]): string {
  return merge(clsx(inputs));
}
