import { createProject, useGetSession } from "api-client";

// Pages for route tests: they read the session through the generated hook, as real pages will.

export function ProjectsPage() {
  const session = useGetSession();
  return (
    <main>
      <h1>Projects</h1>
      <p>{session.data?.user.email}</p>
    </main>
  );
}

export function HomePage() {
  return <h1>Home</h1>;
}

export const TEST_ORG = "11111111-1111-1111-1111-111111111111";

/** A page with one sensitive action; reports how the request ended (the page may be gone). */
export function SensitivePage({ onOutcome }: { onOutcome: (outcome: string) => void }) {
  return (
    <main>
      <h1>Sensitive</h1>
      <button
        type="button"
        onClick={() => {
          createProject(TEST_ORG, { name: "P" }).then(
            () => {
              onOutcome("done");
            },
            (error: unknown) => {
              onOutcome(error instanceof Error ? error.name : "unknown");
            },
          );
        }}
      >
        Run
      </button>
    </main>
  );
}
