import { useGetSession } from "api-client";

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
