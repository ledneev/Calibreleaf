import { SignOutButton } from "@/features/auth/SignOutButton";

/** Temporary home page: the app shell (PR-2b) replaces it. */
export function App() {
  return (
    <main className="flex flex-col gap-4 p-6">
      <h1>BenchPress</h1>
      <SignOutButton />
    </main>
  );
}
