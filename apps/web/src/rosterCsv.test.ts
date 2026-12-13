import { describe, expect, it } from "vitest";
import { linksCsv } from "./rosterCsv";

describe("linksCsv", () => {
  it("quotes cells that hold commas or quotes", () => {
    const csv = linksCsv([
      {
        user_id: "u1",
        email: "farah@dim.edu",
        name: 'Khan, Farah "FK"',
        link: "http://localhost:5173/#/setup-password/abc",
        expires_at: "2026-12-20T10:00:00+00:00",
      },
    ]);
    expect(csv).toBe(
      "email,name,setup_link,expires_at\n" +
        'farah@dim.edu,"Khan, Farah ""FK""",http://localhost:5173/#/setup-password/abc,2026-12-20T10:00:00+00:00\n',
    );
  });

  it("defuses cells that a spreadsheet would run as formulas", () => {
    const csv = linksCsv([
      {
        user_id: "u2",
        email: "x@dim.edu",
        name: "=HYPERLINK(1)",
        link: "l",
        expires_at: "e",
      },
    ]);
    expect(csv.split("\n")[1]).toBe("x@dim.edu,'=HYPERLINK(1),l,e");
  });
});
