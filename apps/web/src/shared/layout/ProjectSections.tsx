import { NavLink } from "react-router";
import { projectExperimentsPath, projectPath } from "@/shared/lib/experiment-history-path";
import { cn } from "@/shared/lib/cn";

export function ProjectSections({ orgId, projectId }: { orgId: string; projectId: string }) {
  const links = [
    { name: "Datasets", path: projectPath(orgId, projectId) },
    { name: "Experiments", path: projectExperimentsPath(orgId, projectId) },
  ];
  return (
    <nav aria-label="Project sections" className="flex flex-wrap gap-4 border-b border-border">
      {links.map(({ name, path }) => (
        <NavLink
          key={name}
          to={path}
          end
          className={({ isActive }) =>
            cn(
              "-mb-px flex min-h-11 items-center border-b-2 px-1 text-label focus-visible:outline-2 focus-visible:outline-ring",
              isActive
                ? "border-primary font-semibold text-primary-text"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )
          }
        >
          {name}
        </NavLink>
      ))}
    </nav>
  );
}
