import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, test } from "vitest";
import type { Incident } from "../../lib/api/types";
import { IncidentRow } from "./IncidentRow";

const incident: Incident = {
  id: "incident-b-checkout-pool-live",
  service: "checkout-api",
  severity: "sev1",
  title: "DB connection pool exhausted — 502s spiking on checkout",
  description: "desc",
  state: "diagnosing",
  metadata: {},
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
};

function renderRow() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route
          path="/"
          element={
            <table>
              <tbody>
                <IncidentRow incident={incident} />
              </tbody>
            </table>
          }
        />
        <Route path="/incidents/:id" element={<p>Detail page reached</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("IncidentRow", () => {
  test("clicking the visible anchor navigates to the incident detail route", () => {
    renderRow();
    fireEvent.click(screen.getByRole("link", { name: /checkout-api/ }));
    expect(screen.getByText("Detail page reached")).toBeInTheDocument();
  });

  test("clicking a non-link cell in the row still navigates (full-row click target)", () => {
    renderRow();
    // The title cell has no anchor of its own — this is exactly the "service-name area but not
    // precisely on the anchor" click a real coordinate-based click can produce.
    fireEvent.click(screen.getByText(incident.title));
    expect(screen.getByText("Detail page reached")).toBeInTheDocument();
  });

  test("clicking the severity cell (furthest from the link) also navigates", () => {
    renderRow();
    fireEvent.click(screen.getByText("SEV1"));
    expect(screen.getByText("Detail page reached")).toBeInTheDocument();
  });

  test("a modified click (e.g. ctrl-click) on a non-link cell does not hijack navigation", () => {
    renderRow();
    fireEvent.click(screen.getByText(incident.title), { ctrlKey: true });
    expect(screen.queryByText("Detail page reached")).not.toBeInTheDocument();
  });
});
