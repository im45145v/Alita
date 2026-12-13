import { describe, expect, it } from "vitest";
import { cleanCode, formatKey, recoveryCodesText } from "./twoStep";

describe("two-step helpers", () => {
  it("groups the setup key in fours", () => {
    expect(formatKey("AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHH")).toBe(
      "AAAA BBBB CCCC DDDD EEEE FFFF GGGG HHHH",
    );
    expect(formatKey("")).toBe("");
  });

  it("keeps six digits of a pasted code", () => {
    expect(cleanCode(" 123 456 ")).toBe("123456");
    expect(cleanCode("12-34-56-78")).toBe("123456");
  });

  it("writes recovery codes as plain text", () => {
    const text = recoveryCodesText(
      ["abcd-efgh-jkmn-pqrs", "tuvw-xyz2-3456-789a"],
      "admin@dim.edu",
      new Date("2026-12-13T10:00:00Z"),
    );
    expect(text).toContain("Account: admin@dim.edu");
    expect(text).toContain("Created: 2026-12-13");
    expect(text).toContain("abcd-efgh-jkmn-pqrs\ntuvw-xyz2-3456-789a");
    expect(text).not.toMatch(/[—!]/);
  });
});
