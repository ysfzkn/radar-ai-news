// The owner's mail about stories waiting for review (table admin_notices, 0006). Nothing else
// tells the owner that the night's run left stories to decide, and the newsletter waits for those
// decisions (see HOLD_UNTIL_HOUR in src/daily.ts), so the hourly job says so: once when stories
// arrived that no notice announced yet, and as a reminder at 07, 12 and 17 while any still wait.
import { istanbulClock } from "./daily";
import { NOTICE_TITLES, noticeMail, type NoticeKind } from "./email";
import type { Env } from "./env";
import { mailConfig, sendOne, type MailConfig } from "./mail";

// Istanbul hours in which a notice may go: from 07:00 to 21:59, never at night.
export const NOTICE_FROM_HOUR = 7;
export const NOTICE_UNTIL_HOUR = 22;
export const REMINDER_HOURS: readonly number[] = [7, 12, 17];

const ADDRESS = /^[a-z0-9._+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$/;

// ADMIN_MAIL_TO, else the sign-in allowlist ADMIN_EMAILS: comma-separated, trimmed, lower-cased;
// anything that is not a plain address is left out.
export function noticeRecipients(env: Env): string[] {
  const raw = env.ADMIN_MAIL_TO?.trim() ? env.ADMIN_MAIL_TO : (env.ADMIN_EMAILS ?? "");
  const all = raw
    .split(",")
    .map((a) => a.trim().toLowerCase())
    .filter((a) => ADDRESS.test(a));
  return [...new Set(all)];
}

interface LastNotice {
  sent_at: string;
  newest_received_at: string | null;
}

export interface NoticeOutcome {
  kind: NoticeKind;
  pending: number;
}

// One call per hourly job; null when nothing was sent. Logs the kind and the count only, never an
// address or Resend's answer.
export async function notifyOwner(
  env: Env,
  now: Date,
  cfg: MailConfig | null = mailConfig(env),
): Promise<NoticeOutcome | null> {
  const to = noticeRecipients(env);
  if (!cfg || to.length === 0) return null;
  const { day, hour } = istanbulClock(now);
  if (hour < NOTICE_FROM_HOUR || hour >= NOTICE_UNTIL_HOUR) return null;

  const waiting = await env.DB
    .prepare("SELECT COUNT(*) AS n, MAX(received_at) AS newest FROM stories WHERE status = 'review'")
    .first<{ n: number; newest: string | null }>();
  const pending = waiting?.n ?? 0;
  if (pending === 0) return null;

  const last = await env.DB
    .prepare("SELECT sent_at, newest_received_at FROM admin_notices ORDER BY sent_at DESC, id DESC LIMIT 1")
    .first<LastNotice>();
  // A story is new when it arrived after the last notice: after the newest story that notice
  // counted, so a story that came in while the job ran is not announced twice.
  const seen = last ? (last.newest_received_at ?? last.sent_at) : null;
  let kind: NoticeKind | null = null;
  if (seen === null || (waiting?.newest ?? "") > seen) kind = "pending";
  else if (REMINDER_HOURS.includes(hour)) {
    const at = istanbulClock(new Date(last!.sent_at));
    if (at.day !== day || at.hour !== hour) kind = "reminder";
  }
  if (!kind) return null;

  const { results } = await env.DB
    .prepare(
      `SELECT t.title FROM stories s JOIN story_texts t ON t.story_uid = s.uid AND t.lang = 'tr'
        WHERE s.status = 'review' ORDER BY s.received_at DESC, s.uid ASC LIMIT ?`,
    )
    .bind(NOTICE_TITLES)
    .all<{ title: string }>();
  const mail = noticeMail({ kind, count: pending, titles: results.map((r) => r.title), adminUrl: `${cfg.publicUrl}/admin` });

  // One notice of a kind per Istanbul hour, even when the job runs again within Resend's 24 hours.
  const result = await sendOne(cfg, { to, mail }, `radar-notice-${kind}-${day}-${hour}`);
  if (!result.ok) {
    console.error("owner notice: not accepted", result.error);
    return null;
  }
  await env.DB
    .prepare("INSERT INTO admin_notices (kind, sent_at, pending, newest_received_at) VALUES (?, ?, ?, ?)")
    .bind(kind, now.toISOString(), pending, waiting?.newest ?? null)
    .run();
  console.log(`owner notice: ${kind}, ${pending} waiting`);
  return { kind, pending };
}
