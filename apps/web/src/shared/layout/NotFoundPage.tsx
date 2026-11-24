import { Link } from "react-router";
import { MESSAGES } from "@/shared/api/errors";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

type Kind = "page" | "organization" | "project" | "dataset" | "experiment";

const TEXT: Record<Kind, string> = {
  page: MESSAGES.page_not_found,
  organization: MESSAGES.organization_not_found,
  project: MESSAGES.project_not_found,
  dataset: MESSAGES.dataset_not_found,
  experiment: MESSAGES.experiment_not_found,
};

/**
 * Nothing to show at this address. Rendered inside the app shell, which owns `<main>`
 * (plan review L5), so this is a section with its own heading.
 */
export function NotFoundPage({ kind = "page" }: { kind?: Kind }) {
  return (
    <section
      aria-labelledby="not-found-heading"
      className={cn("flex max-w-170 flex-col gap-3", PAGE_PADDING)}
    >
      <h1 id="not-found-heading" className="text-title">
        Not found
      </h1>
      <p className="text-muted-foreground">{TEXT[kind]}</p>
      <Link to="/" className="self-start text-primary-text underline underline-offset-2">
        Go to your organizations
      </Link>
    </section>
  );
}
