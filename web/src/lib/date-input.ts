const DISPLAY_DATE = /^(\d{2})\/(\d{2})\/(\d{4})$/;
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

function validDateParts(day: number, month: number, year: number): boolean {
  if (year < 1 || month < 1 || month > 12) return false;
  const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const daysInMonth = [
    31,
    leapYear ? 29 : 28,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31,
  ][month - 1];
  return day >= 1 && day <= daysInMonth!;
}

export function parseDisplayDate(value: string): string | null {
  const match = DISPLAY_DATE.exec(value);
  if (!match) return null;
  const [, dayText, monthText, yearText] = match;
  const day = Number(dayText);
  const month = Number(monthText);
  const year = Number(yearText);
  if (!validDateParts(day, month, year)) return null;
  return `${yearText}-${monthText}-${dayText}`;
}

export function formatIsoDateForDisplay(value: string | null): string {
  if (!value) return '';
  const match = ISO_DATE.exec(value);
  if (!match) return '';
  const [, year, month, day] = match;
  return parseDisplayDate(`${day}/${month}/${year}`)
    ? `${day}/${month}/${year}`
    : '';
}
