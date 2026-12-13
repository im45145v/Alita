export interface SetupLink {
  user_id: string;
  email: string;
  name: string;
  link: string;
  expires_at: string;
}

function csvCell(raw: string): string {
  // A leading = + - or @ would run as a formula when the file is opened in a
  // spreadsheet, so it is defused with a quote mark.
  const value = /^[=+\-@]/.test(raw) ? `'${raw}` : raw;
  return /[",\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

export function linksCsv(links: SetupLink[]): string {
  return (
    "email,name,setup_link,expires_at\n" +
    links
      .map((l) =>
        [l.email, l.name, l.link, l.expires_at].map(csvCell).join(","),
      )
      .join("\n") +
    "\n"
  );
}
