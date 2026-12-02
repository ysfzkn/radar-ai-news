// The owner's mail about stories waiting for review. Resend is never called for real: fetch is a
// fake that accepts every mail.
import { createScheduledController } from "cloudflare:test";
import { env } from "cloudflare:workers";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import sample from "../fixtures/ingest-sample.json";
import { noticeMail } from "../src/email";
import worker from "../src/index";
import { noticeRecipients, notifyOwner } from "../src/notices";
import type { IngestStory } from "../src/schema";
import { insertStories } from "../src/stories";

type Json = Record<string, any>;

const ORIGIN = "https://admin.example";
const mailEnv = {
  ...env,
  RESEND_API_KEY: "test-key",
  MAIL_FROM: "bulten@radar.example",
  PUBLIC_URL: ORIGIN,
  ADMIN_MAIL_TO: "owner@example.com",
} as typeof env;

// 24 November 2026, at the given Istanbul hour and 17 minutes.
const at = (istanbulHour: number, minute = 17) => new Date(Date.UTC(2026, 10, 24, istanbulHour - 3, minute));

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn(async () => Response.json({ id: "x" }));
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(console, "log").mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

let n = 0;
async function waiting(receivedAt: Date, title = "Bekleyen haber"): Promise<string> {
  const s = structuredClone((sample as Json).stories[0]) as Json;
  s.uid = (++n).toString(16).padStart(32, "8");
  s.status = "review";
  s.created_at = receivedAt.toISOString();
  s.texts.tr.title = title;
  await insertStories(env.DB, [s as IngestStory], receivedAt);
  return s.uid;
}

const sent = (call = 0): Json => JSON.parse(fetchMock.mock.calls[call]![1].body as string);
const notices = async () =>
  (await env.DB.prepare("SELECT kind, sent_at, pending FROM admin_notices ORDER BY id").all<Json>()).results;

describe("recipients", () => {
  it("takes ADMIN_MAIL_TO, else ADMIN_EMAILS, and leaves out what is not an address", () => {
    expect(noticeRecipients({ ...env, ADMIN_MAIL_TO: " A@example.com, b@example.com ,nope", ADMIN_EMAILS: "c@example.com" })).toEqual([
      "a@example.com",
      "b@example.com",
    ]);
    expect(noticeRecipients({ ...env, ADMIN_MAIL_TO: " ", ADMIN_EMAILS: "c@example.com" })).toEqual(["c@example.com"]);
    expect(noticeRecipients({ ...env, ADMIN_MAIL_TO: undefined, ADMIN_EMAILS: undefined })).toEqual([]);
  });
});

describe("the owner's notice", () => {
  it("announces the night's stories at 07:17, with their titles, the admin link and the newsletter rule", async () => {
    await waiting(new Date(Date.UTC(2026, 10, 23, 21, 40)), "Birinci <haber>");
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)), "İkinci haber");
    expect(await notifyOwner(mailEnv, at(6))).toBeNull(); // 06:17: not yet
    expect(fetchMock).not.toHaveBeenCalled();

    expect(await notifyOwner(mailEnv, at(7))).toEqual({ kind: "pending", pending: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("https://api.resend.com/emails");
    expect(init.headers["Idempotency-Key"]).toBe("radar-notice-pending-2026-11-24-7");
    const mail = sent();
    expect(mail.to).toEqual(["owner@example.com"]);
    expect(mail.subject).toBe("Radar · 2 haber onayını bekliyor");
    expect(mail.html).toContain("Birinci &lt;haber&gt;");
    expect(mail.html).not.toContain("<haber>");
    expect(mail.html).toContain(`${ORIGIN}/admin`);
    expect(mail.text).toContain("İkinci haber");
    expect(mail.text).toContain("Abonelere bülten, bekleyenler karara bağlanınca gider; en geç 20:00'de yayındakilerle gider.");
    expect(await notices()).toEqual([{ kind: "pending", sent_at: at(7).toISOString(), pending: 2 }]);
  });

  it("sends nothing more until a new story arrives, then announces it", async () => {
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    expect(await notifyOwner(mailEnv, at(7))).toMatchObject({ kind: "pending" });
    expect(await notifyOwner(mailEnv, at(8))).toBeNull();
    expect(await notifyOwner(mailEnv, at(9))).toBeNull();
    await waiting(at(9, 40));
    expect(await notifyOwner(mailEnv, at(10))).toEqual({ kind: "pending", pending: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not announce again a story that arrived while the job ran", async () => {
    // The job's time is 07:17:00; the story came in at 07:17:30, before the job read the queue.
    await waiting(new Date(at(7).getTime() + 30_000));
    expect(await notifyOwner(mailEnv, at(7))).toMatchObject({ kind: "pending" });
    expect(await notifyOwner(mailEnv, at(8))).toBeNull();
  });

  it("reminds the next morning at 07 when yesterday's stories still wait", async () => {
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    await notifyOwner(mailEnv, at(7));
    const nextMorning = new Date(at(7).getTime() + 24 * 60 * 60 * 1000);
    expect(await notifyOwner(mailEnv, nextMorning)).toEqual({ kind: "reminder", pending: 1 });
  });

  it("reminds at 12 and 17 too while stories still wait, once in the hour", async () => {
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    await notifyOwner(mailEnv, at(7));
    expect(await notifyOwner(mailEnv, at(11))).toBeNull();
    expect(await notifyOwner(mailEnv, at(12))).toEqual({ kind: "reminder", pending: 1 });
    expect(await notifyOwner(mailEnv, at(12, 45))).toBeNull();
    expect(await notifyOwner(mailEnv, at(17))).toEqual({ kind: "reminder", pending: 1 });
    expect(sent(2).subject).toBe("Radar · Hatırlatma: 1 haber onayını bekliyor");
    expect(fetchMock.mock.calls[2]![1].headers["Idempotency-Key"]).toBe("radar-notice-reminder-2026-11-24-17");
    expect((await notices()).map((r) => r.kind)).toEqual(["pending", "reminder", "reminder"]);
  });

  it("says nothing when no story waits, at night, or without a recipient or mail settings", async () => {
    expect(await notifyOwner(mailEnv, at(12))).toBeNull();
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    expect(await notifyOwner(mailEnv, at(22))).toBeNull();
    expect(await notifyOwner({ ...mailEnv, ADMIN_MAIL_TO: undefined, ADMIN_EMAILS: undefined }, at(12))).toBeNull();
    expect(await notifyOwner({ ...mailEnv, RESEND_API_KEY: undefined }, at(12))).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("falls back to ADMIN_EMAILS", async () => {
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    await notifyOwner({ ...mailEnv, ADMIN_MAIL_TO: undefined, ADMIN_EMAILS: "a@example.com,b@example.com" }, at(7));
    expect(sent().to).toEqual(["a@example.com", "b@example.com"]);
  });

  it("records nothing when Resend refuses, so the next hour tries again", async () => {
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    fetchMock.mockResolvedValueOnce(Response.json({ message: "owner@example.com quota" }, { status: 429 }));
    expect(await notifyOwner(mailEnv, at(7))).toBeNull();
    expect(await notices()).toEqual([]);
    expect(err.mock.calls).toEqual([["owner notice: not accepted", "rate_limited"]]);
    expect(await notifyOwner(mailEnv, at(8))).toMatchObject({ kind: "pending" });
  });

  it("runs from the hourly job", async () => {
    await waiting(new Date(Date.UTC(2026, 10, 23, 22, 0)));
    await worker.scheduled(createScheduledController({ scheduledTime: at(7) }), mailEnv, {} as ExecutionContext);
    expect((await notices()).map((r) => r.kind)).toEqual(["pending"]);
  });
});

describe("the notice mail", () => {
  it("lists at most ten titles and says how many more wait", () => {
    const titles = Array.from({ length: 12 }, (_, i) => `Haber ${i + 1}`);
    const mail = noticeMail({ kind: "pending", count: 14, titles, adminUrl: `${ORIGIN}/admin` });
    expect(mail.text).toContain("- Haber 10");
    expect(mail.text).not.toContain("Haber 11");
    expect(mail.text).toContain("ve 4 haber daha");
    expect(mail.html).toContain("ve 4 haber daha");
  });
});
