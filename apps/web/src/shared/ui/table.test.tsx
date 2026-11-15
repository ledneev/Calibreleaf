import { fireEvent, render, screen } from "@testing-library/react";
import {
  SortableHead,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "./table";

function Sample({ onSort = () => undefined }: { onSort?: () => void }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <SortableHead sort="descending" onSort={onSort}>
            Quality
          </SortableHead>
          <SortableHead sort={undefined} onSort={onSort}>
            Cost
          </SortableHead>
          <TableHead>Result</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow best>
          <TableCell>88.4%</TableCell>
          <TableCell>$0.42</TableCell>
          <TableCell>Pass</TableCell>
        </TableRow>
      </TableBody>
    </Table>
  );
}

test("column headers are scoped and sortable ones expose aria-sort", () => {
  render(<Sample />);
  const headers = screen.getAllByRole("columnheader");
  expect(headers.map((h) => h.getAttribute("scope"))).toEqual(["col", "col", "col"]);
  expect(screen.getByRole("columnheader", { name: /Quality/ })).toHaveAttribute(
    "aria-sort",
    "descending",
  );
  expect(screen.getByRole("columnheader", { name: /Cost/ })).toHaveAttribute("aria-sort", "none");
  expect(screen.getByRole("columnheader", { name: "Result" })).not.toHaveAttribute("aria-sort");
});

test("the sort control is a button", () => {
  const onSort = vi.fn();
  render(<Sample onSort={onSort} />);
  fireEvent.click(screen.getByRole("button", { name: /Cost/ }));
  expect(onSort).toHaveBeenCalledOnce();
});

test("the best row is tinted and marked", () => {
  render(<Sample />);
  const row = screen.getByRole("row", { name: /88.4%/ });
  expect(row).toHaveClass("bg-best-row");
  expect(row).toHaveAttribute("data-best", "true");
});
