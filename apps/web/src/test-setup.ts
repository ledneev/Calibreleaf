import "@testing-library/jest-dom/vitest";

// jsdom lacks a few browser APIs that Radix primitives call (menus, popper positioning).
// Stubs only, no behaviour: tests assert roles, focus and keyboard handling, not layout.
class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
if (!("ResizeObserver" in globalThis)) globalThis.ResizeObserver = ResizeObserverStub;

const proto = HTMLElement.prototype as Partial<HTMLElement>;
proto.hasPointerCapture ??= () => false;
proto.releasePointerCapture ??= () => undefined;
proto.scrollIntoView ??= () => undefined;
