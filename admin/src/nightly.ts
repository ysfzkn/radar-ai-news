// The nightly start of the daily workflow, from the hourly job. GitHub's own cron for daily.yml
// starts hours late, so the Worker starts it itself in the first hours of the Istanbul day: at
// 00:17, and again every hour until 04:17 while today's runs failed, so the edition is written
// well before the morning mail.
import { istanbulClock } from "./daily";
import type { Env } from "./env";
import { dispatchRun, githubConfig, isActive, listRuns, type WorkflowRun } from "./github";
import { finishDispatch, reserveDispatch } from "./runs";
import { istanbulDay } from "./stories";

// Istanbul hours in which the job may start a run: 00 to 04.
export const NIGHT_HOURS: readonly number[] = [0, 1, 2, 3, 4];
// After this many finished runs today that did not succeed, the night gives up: retrying the
// same failure every hour only spends.
export const MAX_FAILED = 3;
// Who the run page's history shows as having started it.
export const NIGHTLY_ACTOR = "zamanlayıcı";

export type NightlyOutcome = "off" | "not_now" | "unknown" | "done" | "running" | "gave_up" | "cooldown" | "dispatched" | "failed";

// What to do, given today's runs (created at or after Istanbul midnight).
export function nightlyDecision(today: readonly WorkflowRun[]): "running" | "done" | "gave_up" | "start" {
  if (today.some(isActive)) return "running";
  if (today.some((r) => r.state === "success")) return "done";
  // Every other finished state (failure, cancelled, skipped, timed out) counts as a failed try.
  if (today.length >= MAX_FAILED) return "gave_up";
  return "start";
}

// One call per hourly job. Logs a line for what it did, never the token or GitHub's answer.
export async function startNightly(env: Env, now: Date): Promise<NightlyOutcome> {
  const cfg = githubConfig(env);
  if (!cfg) return "off";
  if (!NIGHT_HOURS.includes(istanbulClock(now).hour)) return "not_now";
  const runs = await listRuns(cfg);
  if (!runs.ok) {
    // A run already going cannot be ruled out; the next hour tries again.
    console.error("nightly run: the runs could not be read", runs.error);
    return "unknown";
  }
  const { start } = istanbulDay(now);
  const decision = nightlyDecision(runs.runs.filter((r) => r.createdAt >= start));
  if (decision === "gave_up") {
    console.log(`nightly run: ${MAX_FAILED} runs failed today, not starting another`);
    return "gave_up";
  }
  if (decision !== "start") return decision;
  const inputs = { mode: "normal", stories: null, once: true } as const;
  const id = await reserveDispatch(env.DB, NIGHTLY_ACTOR, inputs, now);
  if (id === null) return "cooldown";
  const result = await dispatchRun(cfg, inputs);
  await finishDispatch(env.DB, id, result, new Date());
  if (!result.ok) {
    console.error("nightly run: GitHub did not start it", result.error);
    return "failed";
  }
  console.log("nightly run: started");
  return "dispatched";
}
