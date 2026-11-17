import { useOrg } from "@/shared/org/org-context";

// Temporary pages of an organization: the projects list arrives in PR-3, the members page in
// PR-2b-2. They only prove that the guard's organization reaches the page.

export function ProjectsPlaceholder() {
  const org = useOrg();
  return <Placeholder title="Projects" orgName={org.name} />;
}

export function MembersPlaceholder() {
  const org = useOrg();
  return <Placeholder title="Members" orgName={org.name} />;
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
