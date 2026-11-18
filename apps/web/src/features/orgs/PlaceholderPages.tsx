import { useOrg } from "@/shared/org/org-context";

// Temporary page of an organization: the projects list arrives in PR-3. It only proves that the
// guard's organization reaches the page.

export function ProjectsPlaceholder() {
  const org = useOrg();
  return <Placeholder title="Projects" orgName={org.name} />;
}

function Placeholder({ title, orgName }: { title: string; orgName: string }) {
  return (
    <section aria-labelledby="page-heading" className="flex flex-col gap-2 p-6">
      <p className="overline-label text-muted-foreground">{orgName}</p>
      <h1 id="page-heading" className="font-heading text-headline">
        {title}
      </h1>
      <p className="text-muted-foreground">Nothing here yet.</p>
    </section>
  );
}
