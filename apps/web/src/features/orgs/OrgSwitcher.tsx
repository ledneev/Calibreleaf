import { useNavigate, useParams } from "react-router";
import { useSessionData } from "@/shared/auth/use-session-data";
import { cn } from "@/shared/lib/cn";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";

const ROLE: Record<string, string> = { owner: "Owner", admin: "Admin", member: "Member" };

/**
 * The organizations of the user, from the session (the API lists them by name): the same list
 * that "/" picks the first of, refreshed with the session, so the two never disagree (plan
 * review L7). The one in the URL is checked; a choice opens its projects. Names need not be
 * unique, so each item also says the role. Outside an organization nothing is checked.
 */
export function OrgSwitcher() {
  const { orgId } = useParams();
  const navigate = useNavigate();
  const list = useSessionData()?.organizations;
  const current = list?.find((org) => org.id === orgId);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        className={cn(
          "flex h-11 w-full items-center gap-2 rounded-sm border lg:h-9 border-border bg-background px-2 text-left font-medium",
          "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
        )}
      >
        <span className="min-w-0 flex-1 truncate">{current?.name ?? "Organizations"}</span>
        <span aria-hidden="true" className="text-caption text-muted-foreground">
          ▾
        </span>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuLabel>Organizations</DropdownMenuLabel>
        {list?.length === 0 && <DropdownMenuItem disabled>No organizations</DropdownMenuItem>}
        {list !== undefined && list.length > 0 && (
          <DropdownMenuRadioGroup
            value={current?.id ?? ""}
            onValueChange={(id) => {
              void navigate(`/orgs/${id}/projects`);
            }}
          >
            {list.map((org) => (
              <DropdownMenuRadioItem key={org.id} value={org.id}>
                <span className="min-w-0 flex-1 truncate">{org.name}</span>
                <span className="text-caption text-muted-foreground">{ROLE[org.role]}</span>
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
