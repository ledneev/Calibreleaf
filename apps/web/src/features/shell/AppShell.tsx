import type { ReactNode } from "react";
import { Outlet } from "react-router";

/**
 * The frame of every signed-in page: a header with the account controls, then the page in
 * `<main>` (the shell owns the landmark; pages render sections). Controls of other features
 * come in as props from router.tsx, so this feature imports none of them (decision Р-2b-5).
 */
export function AppShell({ accountMenu }: { accountMenu: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <header className="flex items-center justify-end gap-3 border-b border-border px-6 py-3">
        {accountMenu}
      </header>
      <main className="flex-1">
        <Outlet />
      </main>
    </div>
  );
}
