import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/shared/lib/cn";

export function Table({ className, ...props }: ComponentProps<"table">) {
  return (
    <table
      data-slot="table"
      className={cn("w-full border-collapse text-left text-body", className)}
      {...props}
    />
  );
}

/** Header row: small uppercase mono on the muted surface. */
export function TableHeader({ className, ...props }: ComponentProps<"thead">) {
  return <thead className={cn("bg-muted text-muted-foreground", className)} {...props} />;
}

export function TableBody(props: ComponentProps<"tbody">) {
  return <tbody {...props} />;
}

type TableRowProps = ComponentProps<"tr"> & {
  /** The best-value row of a comparison: highlight tint (the only row use of highlight). */
  best?: boolean;
};

export function TableRow({ className, best = false, ...props }: TableRowProps) {
  return (
    <tr
      data-slot="table-row"
      data-best={best || undefined}
      className={cn(
        "border-b border-border",
        best && "bg-best-row font-medium",
        "focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
        className,
      )}
      {...props}
    />
  );
}

export function TableHead({ className, scope, ...props }: ComponentProps<"th">) {
  return (
    <th
      scope={scope ?? "col"}
      className={cn("overline-label border-b border-border px-3 py-2 font-medium", className)}
      {...props}
    />
  );
}

export function TableCell({ className, ...props }: ComponentProps<"td">) {
  return <td className={cn("px-3 py-cell-y align-middle", className)} {...props} />;
}

export type SortDirection = "ascending" | "descending";

type SortableHeadProps = {
  children: ReactNode;
  /** Direction when this column is the sort key, otherwise undefined. */
  sort: SortDirection | undefined;
  onSort: () => void;
  className?: string;
};

/** A column header that sorts. aria-sort tells assistive tech the current order. */
export function SortableHead({ children, sort, onSort, className }: SortableHeadProps) {
  return (
    <TableHead aria-sort={sort ?? "none"} className={cn("p-0", className)}>
      <button
        type="button"
        onClick={onSort}
        className="overline-label flex w-full cursor-pointer items-center gap-1 px-3 py-2 text-left font-medium hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
      >
        {children}
        <span aria-hidden="true" className="w-2.5">
          {sort === "ascending" ? "↑" : sort === "descending" ? "↓" : ""}
        </span>
      </button>
    </TableHead>
  );
}
