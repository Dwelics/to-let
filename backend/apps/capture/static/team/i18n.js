/* Words and formats (D-36). Every word comes from the copy deck (copy.generated.js); numbers
 * and dates follow the standard §8: Western digits with Indian grouping in BOTH languages,
 * English dates day-first ("1 Dec"), Kannada month-first ("ಡಿಸೆಂಬರ್ 1"). Never the phone's
 * own number or date formats (they print "₹150,000" and "1.5 million"). */
import { COPY } from "./copy.generated.js";

let language = "en";

export const LANGUAGES = ["en", "kn"];

export function setLanguage(value) {
  language = LANGUAGES.includes(value) ? value : "en";
  document.documentElement.lang = language;
}

export const getLanguage = () => language;
export const otherLanguage = () => (language === "en" ? "kn" : "en");

/** The deck's words for `key` in the current language, {placeholders} filled in. */
export function t(key, vars = {}) {
  const row = COPY[key];
  let text = row ? row[language] || row.en : key;
  for (const [name, value] of Object.entries(vars)) text = text.split(`{${name}}`).join(String(value));
  return text;
}

/** `key` exists in the deck (for codes from the server, e.g. error.<code>). */
export const has = (key) => Object.hasOwn(COPY, key);

/** Indian grouping, the same in every language: 150000 -> "1,50,000" (apps/core/money.py). */
export function inr(amount) {
  const digits = String(Math.trunc(Math.abs(Number(amount) || 0)));
  const sign = Number(amount) < 0 ? "-" : "";
  if (digits.length <= 3) return sign + digits;
  return `${sign}${digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${digits.slice(-3)}`;
}

export const money = (amount) => t("fmt.money", { amount: inr(amount) });
export const months = (n) => (Number(n) === 1 ? t("fmt.one_month") : t("fmt.months", { n }));

/** "2026-12-01" -> "1 Dec" / "ಡಿಸೆಂಬರ್ 1" (never a date made only of numbers). */
export function formatDate(iso) {
  const [, month, day] = String(iso).split("-").map(Number);
  if (!month || !day) return "";
  return t("fmt.date", { day, month: t(`fmt.month.${month}`) });
}

/** Today in India as "YYYY-MM-DD" (the phone's clock, Asia/Kolkata like the server). */
export function todayIso(now = new Date()) {
  const india = new Date(now.getTime() + (330 + now.getTimezoneOffset()) * 60000);
  return isoDate(india.getFullYear(), india.getMonth() + 1, india.getDate());
}

export function isoDate(year, month, day) {
  const mm = String(month).padStart(2, "0");
  const dd = String(day).padStart(2, "0");
  return `${year}-${mm}-${dd}`;
}

/** The dates owners say most: the 1st and 15th of next month, and the 1st after (F1-07). */
export function likelyDates(today = todayIso()) {
  const [year, month] = today.split("-").map(Number);
  const next = month === 12 ? [year + 1, 1] : [year, month + 1];
  const after = next[1] === 12 ? [next[0] + 1, 1] : [next[0], next[1] + 1];
  return [isoDate(next[0], next[1], 1), isoDate(next[0], next[1], 15), isoDate(after[0], after[1], 1)];
}
