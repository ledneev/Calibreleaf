import { Outlet } from "react-router";
import { SessionEvents } from "@/features/auth/SessionEvents";

/** Root of the app's routes: session events for every page, then the page. */
export function RootLayout() {
  return (
    <>
      <SessionEvents />
      <Outlet />
    </>
  );
}
