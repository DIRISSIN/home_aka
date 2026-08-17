// ============================================================================
// NIGHT OWL MONTH — Supabase Edge Function (v2, deterministic aggregator)
//
// Populates public.market_stats_monthly:
//   id | month_end DATE | report_data JSONB | created_at TIMESTAMP
//
// Pipeline:
//   1. Fetch the last 4 rows from market_stats_weekly   (weekly narratives)
//   2. Fetch the last 30 days from the daily stats table (hard metrics)
//   3. Aggregate into one structured JSON (macro shifts, BTC sentiment,
//      key-metric timeline) — pure TypeScript, no LLM call.
//   4. Insert/update report_data for month_end = run date.
//
// Deploy:   supabase functions deploy night-owl-month
// Invoke:   POST https://<ref>.supabase.co/functions/v1/night-owl-month
// Schedule: see pg_cron snippet at the bottom of this file.
// ============================================================================

import { createClient, SupabaseClient } from "npm:@supabase/supabase-js@2";

// ── TABLE NAMES — adjust here if your schema differs ────────────────────────
// The daily Night Owl scenario in this ecosystem upserts into "market_stats"
// (columns: date, confidence_ledger, mvrv_ratio, fear_greed_score, yield_curve).
// If you rename it to market_stats_daily, change ONLY this constant.
const DAILY_TABLE = "market_stats";
const WEEKLY_TABLE = "market_stats_weekly";
const MONTHLY_TABLE = "market_stats_monthly";

const LOOKBACK_DAYS = 30;
const WEEKLY_REPORT_COUNT = 4;

// ── Row shapes ───────────────────────────────────────────────────────────────
interface DailyRow {
  date: string;
  confidence_ledger: string | null;
  mvrv_ratio: number | string | null;
  fear_greed_score: number | string | null;
  yield_curve: number | string | null;
}

interface WeeklyRow {
  week_start: string;
  week_end: string;
  weekly_context: string;
}

// ── Numeric helpers (Supabase returns numerics as strings) ──────────────────
function num(value: number | string | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function round(value: number | null, places = 4): number | null {
  if (value === null) return null;
  const f = 10 ** places;
  return Math.round(value * f) / f;
}

interface SeriesStats {
  first: number | null;
  last: number | null;
  min: number | null;
  max: number | null;
  avg: number | null;
  delta: number | null;
  trend: "rising" | "falling" | "flat" | "no_data";
}

/** first/last/min/max/avg/delta/trend for one metric across the month. */
function seriesStats(values: Array<number | null>): SeriesStats {
  const clean = values.filter((v): v is number => v !== null);
  if (clean.length === 0) {
    return { first: null, last: null, min: null, max: null, avg: null, delta: null, trend: "no_data" };
  }
  const first = clean[0];
  const last = clean[clean.length - 1];
  const delta = last - first;
  // "flat" = moved less than 1% of the metric's own range (or absolute epsilon).
  const range = Math.max(...clean) - Math.min(...clean);
  const flatThreshold = Math.max(range * 0.05, 1e-9);
  const trend = Math.abs(delta) <= flatThreshold ? "flat" : delta > 0 ? "rising" : "falling";
  return {
    first: round(first),
    last: round(last),
    min: round(Math.min(...clean)),
    max: round(Math.max(...clean)),
    avg: round(clean.reduce((a, b) => a + b, 0) / clean.length),
    delta: round(delta),
    trend,
  };
}

function classifyFearGreed(score: number | null): string {
  if (score === null) return "unknown";
  if (score <= 24) return "extreme_fear";
  if (score <= 44) return "fear";
  if (score <= 55) return "neutral";
  if (score <= 75) return "greed";
  return "extreme_greed";
}

// ── Aggregation core ─────────────────────────────────────────────────────────
function buildMonthlyReport(daily: DailyRow[], weekly: WeeklyRow[]) {
  // daily arrives ordered by date ASC.
  const mvrv = seriesStats(daily.map((d) => num(d.mvrv_ratio)));
  const fearGreed = seriesStats(daily.map((d) => num(d.fear_greed_score)));
  const yieldCurve = seriesStats(daily.map((d) => num(d.yield_curve)));

  const yieldValues = daily.map((d) => num(d.yield_curve));
  const invertedDays = yieldValues.filter((v) => v !== null && v < 0).length;

  const latestDaily = daily.length > 0 ? daily[daily.length - 1] : null;

  return {
    meta: {
      generated_at: new Date().toISOString(),
      window_days: LOOKBACK_DAYS,
      daily_rows_found: daily.length,
      weekly_reports_found: weekly.length,
      sources: { daily_table: DAILY_TABLE, weekly_table: WEEKLY_TABLE },
    },

    // Structural macro evolution over the month.
    macro_shifts: {
      mvrv_ratio: {
        ...mvrv,
        verdict:
          mvrv.trend === "no_data"
            ? "no_data"
            : mvrv.last !== null && mvrv.last < 1.0
              ? "undervaluation_zone"
              : mvrv.trend === "falling"
                ? "cooling_toward_accumulation"
                : "no_structural_undervaluation",
      },
      yield_curve: {
        ...yieldCurve,
        inverted_days: invertedDays,
        recession_signal: invertedDays > 0,
      },
    },

    // Crowd positioning over the month.
    btc_sentiment: {
      fear_greed: {
        ...fearGreed,
        classification_start: classifyFearGreed(fearGreed.first),
        classification_end: classifyFearGreed(fearGreed.last),
        month_shape:
          fearGreed.trend === "no_data"
            ? "no_data"
            : fearGreed.trend === "rising"
              ? "fear_bleeding_into_greed"
              : fearGreed.trend === "falling"
                ? "greed_collapsing_into_fear"
                : "sentiment_paralysis",
      },
    },

    // Full numeric timeline — the FED episode's chart fuel (4 numbers/day).
    key_metrics_timeline: daily.map((d) => ({
      date: d.date,
      mvrv: round(num(d.mvrv_ratio)),
      fear_greed: num(d.fear_greed_score),
      yield_curve: round(num(d.yield_curve)),
    })),

    // The month's narrative arc, oldest → newest, verbatim Night Owl weeklies.
    weekly_narratives: weekly.map((w) => ({
      week_start: w.week_start,
      week_end: w.week_end,
      report: w.weekly_context,
    })),

    // Today's exact pulse — the "immediate reaction" side of the collision.
    latest_daily_report: latestDaily
      ? { date: latestDaily.date, report: latestDaily.confidence_ledger ?? "" }
      : null,
  };
}

// ── Data access ──────────────────────────────────────────────────────────────
async function fetchWeekly(supabase: SupabaseClient): Promise<WeeklyRow[]> {
  const { data, error } = await supabase
    .from(WEEKLY_TABLE)
    .select("week_start, week_end, weekly_context")
    .order("week_end", { ascending: false })
    .limit(WEEKLY_REPORT_COUNT);
  if (error) throw new Error(`${WEEKLY_TABLE} query failed: ${error.message}`);
  return (data ?? []).reverse(); // chronological, oldest first
}

async function fetchDaily(supabase: SupabaseClient): Promise<DailyRow[]> {
  const since = new Date();
  since.setDate(since.getDate() - LOOKBACK_DAYS);
  const sinceIso = since.toISOString().slice(0, 10);

  const { data, error } = await supabase
    .from(DAILY_TABLE)
    .select("date, confidence_ledger, mvrv_ratio, fear_greed_score, yield_curve")
    .gte("date", sinceIso)
    .order("date", { ascending: true });
  if (error) throw new Error(`${DAILY_TABLE} query failed: ${error.message}`);
  return data ?? [];
}

/** Insert, or update if a row for this month_end already exists (idempotent re-runs). */
async function persistReport(
  supabase: SupabaseClient,
  monthEnd: string,
  report: unknown,
): Promise<"inserted" | "updated"> {
  const { data: existing, error: findError } = await supabase
    .from(MONTHLY_TABLE)
    .select("id")
    .eq("month_end", monthEnd)
    .limit(1);
  if (findError) throw new Error(`${MONTHLY_TABLE} lookup failed: ${findError.message}`);

  if (existing && existing.length > 0) {
    const { error } = await supabase
      .from(MONTHLY_TABLE)
      .update({ report_data: report })
      .eq("id", existing[0].id);
    if (error) throw new Error(`${MONTHLY_TABLE} update failed: ${error.message}`);
    return "updated";
  }

  const { error } = await supabase
    .from(MONTHLY_TABLE)
    .insert({ month_end: monthEnd, report_data: report });
  if (error) throw new Error(`${MONTHLY_TABLE} insert failed: ${error.message}`);
  return "inserted";
}

// ── Handler ──────────────────────────────────────────────────────────────────
Deno.serve(async (_req) => {
  try {
    const url = Deno.env.get("SUPABASE_URL");
    const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
    if (!url || !serviceKey) {
      return Response.json(
        { status: "error", message: "Missing SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY" },
        { status: 500 },
      );
    }

    const supabase = createClient(url, serviceKey, {
      auth: { persistSession: false },
    });

    const [weekly, daily] = await Promise.all([
      fetchWeekly(supabase),
      fetchDaily(supabase),
    ]);

    if (weekly.length === 0 && daily.length === 0) {
      return Response.json(
        { status: "error", message: "No weekly or daily data found — nothing to aggregate" },
        { status: 422 },
      );
    }

    const report = buildMonthlyReport(daily, weekly);
    const monthEnd = new Date().toISOString().slice(0, 10);
    const action = await persistReport(supabase, monthEnd, report);

    console.log(
      `night-owl-month ${action}: month_end=${monthEnd}, ` +
        `daily=${daily.length}, weekly=${weekly.length}`,
    );
    return Response.json({
      status: "success",
      action,
      month_end: monthEnd,
      daily_rows: daily.length,
      weekly_reports: weekly.length,
    });
  } catch (err) {
    console.error("night-owl-month failed:", err);
    return Response.json({ status: "error", message: String(err) }, { status: 500 });
  }
});

/* ── SCHEDULING (run in the Supabase SQL editor) ──────────────────────────────

-- Prerequisites (one-time):
--   create extension if not exists pg_cron;
--   create extension if not exists pg_net;

-- Fire at 23:55 on the TRUE last day of every month. pg_cron has no
-- "last day" token, so we run on days 28-31 and guard with "tomorrow is the 1st".
select cron.schedule(
  'night-owl-month-eom',
  '55 23 28-31 * *',
  $$
  select net.http_post(
    url     := 'https://<project-ref>.supabase.co/functions/v1/night-owl-month',
    headers := jsonb_build_object(
      'Content-Type',  'application/json',
      'Authorization', 'Bearer ' || '<service-role-key>'
    ),
    body    := '{}'::jsonb
  )
  where extract(day from (current_date + interval '1 day')) = 1;
  $$
);

-- Inspect / remove:
--   select * from cron.job;
--   select cron.unschedule('night-owl-month-eom');
─────────────────────────────────────────────────────────────────────────── */
