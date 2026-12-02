// The nightly start of the daily workflow from the hourly job. GitHub is never called for real:
// fetch is replaced by a fake that answers like the two endpoints used.
import { createScheduledController } from "cloudflare:test";
import { env } from "cloudflare:workers";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index";
import { MAX_FAILED, NIGHTLY_ACTOR, startNightly } from "../src/nightly";
import { recentDispatches } from "../src/runs";

type Json = Record<string, any>;

const REPO = "owner/radar-news";
// An invented value of the right shape; not a token anywhere.
const TOKEN = "github_pat_TESTONLY0000000000000000000000000000";
const configured = { ...env, GITHUB_REPO: REPO, GITHUB_DISPATCH_TOKEN: TOKEN } as typeof env;
const RUNS_URL = `https://api.github.com/repos/${REPO}/actions/workflows/daily.yml/runs?per_page=8`;
const DISPATCH_URL = `https://api.github.com/repos/${REPO}/actions/workflows/daily.yml/dispatches`;

// 24 November 2026 in Istanbul (UTC+3): midnight there is 21:00 UTC on the 23rd.
const at = (istanbulHour: number) => new Date(Date.UTC(2026, 10, 23, 21 + istanbulHour, 17));
const MIDNIGHT = "2026-11-23T21:00:00Z";
const YESTERDAY = "2026-11-23T04:16:02Z";

let nextId = 100;
const run = (over: Json = {}): Json => ({
  id: ++nextId,
  name: "Daily",
  display_title: "Daily · normal",
  status: "completed",
  conclusion: "failure",
  event: "workflow_dispatch",
  created_at: "2026-11-23T21:17:05Z",
  updated_at: "2026-11-23T21:20:00Z",
  triggering_actor: { login: "ysfzkn" },
  ...over,
});
const runsResponse = (runs: unknown[]) => Response.json({ total_count: runs.length, workflow_runs: runs });

let calls: { url: string; init: RequestInit }[];
let listed: Json[];
let dispatchStatus: number;
beforeEach(() => {
  calls = [];
  listed = [];
  dispatchStatus = 204;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      calls.push({ url, init });
      if (url === RUNS_URL) return runsResponse(listed);
      if (url === DISPATCH_URL) return new Response(null, { status: dispatchStatus });
      throw new Error(`unexpected request to ${url}`);
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const dispatches = () => calls.filter((c) => c.url === DISPATCH_URL);
let log: ReturnType<typeof vi.spyOn>;
let err: ReturnType<typeof vi.spyOn>;
const quiet = () => {
  log = vi.spyOn(console, "log").mockImplementation(() => {});
  err = vi.spyOn(console, "error").mockImplementation(() => {});
};

describe("the nightly start", () => {
  it("starts a normal run with once at 00:17 and records it as the scheduler's", async () => {
    quiet();
    listed = [run({ created_at: YESTERDAY, conclusion: "success" })];
    expect(await startNightly(configured, at(0))).toBe("dispatched");
    expect(dispatches()).toHaveLength(1);
    expect(JSON.parse(String(dispatches()[0]!.init.body))).toEqual({
      ref: "main",
      inputs: { mode: "normal", max_stories: "", once: "true" },
    });
    const [row] = await recentDispatches(env.DB);
    expect(row).toMatchObject({ actor: NIGHTLY_ACTOR, mode: "normal", max_stories: null, outcome: "dispatched" });
  });

  it.each([5, 6, 12, 23])("does nothing at %i:17", async (hour) => {
    expect(await startNightly(configured, at(hour))).toBe("not_now");
    expect(calls).toHaveLength(0);
  });

  it.each([0, 1, 2, 3, 4])("may start at %i:17", async (hour) => {
    quiet();
    expect(await startNightly(configured, at(hour))).toBe("dispatched");
  });

  it("does nothing without the GitHub settings", async () => {
    expect(await startNightly(env, at(0))).toBe("off");
    expect(calls).toHaveLength(0);
  });

  it.each([
    ["queued", { status: "queued", conclusion: null }, "running"],
    ["in progress", { status: "in_progress", conclusion: null }, "running"],
    ["succeeded", { conclusion: "success" }, "done"],
  ])("does nothing when today's run is %s", async (_, over, outcome) => {
    listed = [run(over)];
    expect(await startNightly(configured, at(2))).toBe(outcome);
    expect(dispatches()).toHaveLength(0);
  });

  it("retries after fewer than MAX_FAILED failed runs today, and gives up at MAX_FAILED", async () => {
    quiet();
    listed = [run(), run({ conclusion: "timed_out" })];
    expect(await startNightly(configured, at(3))).toBe("dispatched");
    listed = Array.from({ length: MAX_FAILED }, () => run());
    expect(await startNightly(configured, at(4))).toBe("gave_up");
    expect(dispatches()).toHaveLength(1);
    expect(log.mock.calls).toContainEqual([`nightly run: ${MAX_FAILED} runs failed today, not starting another`]);
  });

  it("counts only runs created since Istanbul midnight", async () => {
    quiet();
    listed = [
      run({ created_at: "2026-11-23T20:59:59Z", conclusion: "success" }),
      run({ created_at: "2026-11-23T20:00:00Z" }),
      run({ created_at: "2026-11-23T19:00:00Z" }),
      run({ created_at: "2026-11-23T18:00:00Z" }),
    ];
    expect(await startNightly(configured, at(1))).toBe("dispatched");
    listed = [run({ created_at: MIDNIGHT, conclusion: "success" })];
    expect(await startNightly(configured, at(2))).toBe("done");
  });

  it("does not start when GitHub's list cannot be read", async () => {
    quiet();
    vi.mocked(fetch).mockImplementationOnce(async () => new Response("", { status: 503 }));
    expect(await startNightly(configured, at(0))).toBe("unknown");
    expect(dispatches()).toHaveLength(0);
  });

  it("records a start GitHub refused as failed", async () => {
    quiet();
    dispatchStatus = 422;
    expect(await startNightly(configured, at(0))).toBe("failed");
    const [row] = await recentDispatches(env.DB);
    expect(row).toMatchObject({ actor: NIGHTLY_ACTOR, outcome: "failed", failure: "invalid" });
  });

  it("keeps to the run page's cool-down", async () => {
    quiet();
    await env.DB
      .prepare("INSERT INTO run_dispatches (actor, requested_at, mode, outcome) VALUES ('a@example.com', ?, 'normal', 'dispatched')")
      .bind(new Date(at(0).getTime() - 60_000).toISOString())
      .run();
    expect(await startNightly(configured, at(0))).toBe("cooldown");
    expect(dispatches()).toHaveLength(0);
  });

  it("runs from the hourly job, and a failure there stops nothing else", async () => {
    quiet();
    await worker.scheduled(createScheduledController({ scheduledTime: at(0) }), configured, {} as ExecutionContext);
    expect(dispatches()).toHaveLength(1);
    vi.mocked(fetch).mockImplementation(async () => {
      throw new TypeError("network down");
    });
    await worker.scheduled(createScheduledController({ scheduledTime: at(1) }), configured, {} as ExecutionContext);
    expect(err.mock.calls).toContainEqual(["nightly run: the runs could not be read", "unavailable"]);
  });
});
