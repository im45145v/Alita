import { studentNotice, type Accommodation } from "../accommodations";

/** What applies to this student, shown before the viva starts. */
export default function AccommodationNotice({
  accommodation,
}: {
  accommodation: Accommodation | null | undefined;
}) {
  const lines = studentNotice(accommodation);
  if (!lines.length) return null;
  return (
    <div className="accommodation-notice" data-testid="accommodation-notice">
      <strong>Your accommodations for this viva</strong>
      {lines.map((line) => (
        <p key={line}>{line}</p>
      ))}
    </div>
  );
}
