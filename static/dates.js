// The one place a time is formatted for a person: mm/dd/YYYY and an unpadded hour.

function twoDigits(number) {
  return String(number).padStart(2, '0');
}

// `seconds` since the epoch as "11/29/2026 2:09 PM", or "never" when there is none.
export function formatWhen(seconds) {
  if (!seconds) return 'never';
  const date = new Date(seconds * 1000);
  const hour = date.getHours() % 12 || 12;
  const half = date.getHours() < 12 ? 'AM' : 'PM';
  return `${twoDigits(date.getMonth() + 1)}/${twoDigits(date.getDate())}/${date.getFullYear()} `
    + `${hour}:${twoDigits(date.getMinutes())} ${half}`;
}

// A day stored as "YYYY-MM-DD" as "mm/dd/YYYY". Split by hand: read as a time, it would be the day before west of Greenwich.
export function formatDay(day) {
  const [year, month, date] = day.split('-');
  return `${month}/${date}/${year}`;
}

// Today here, as a stored day is written.
export function todayIso(now = new Date()) {
  return `${now.getFullYear()}-${twoDigits(now.getMonth() + 1)}-${twoDigits(now.getDate())}`;
}
