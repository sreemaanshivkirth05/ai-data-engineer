import { lazy, Suspense } from "react";
import type { AnswerChartSpec } from "@/lib/types";

const EChart = lazy(() => import("@/components/charts/EChart"));

/**
 * Turn the engine's chart description into an ECharts option.
 *
 * The engine decides *whether* a chart earns its place and what it shows;
 * this only decides how it looks. Axis labels may be shortened — 1.2K on an
 * axis is a label, not a claim — but the answer sentence beside it always
 * carries the exact figure.
 */
export function AnswerChart({ chart }: { chart: AnswerChartSpec }) {
  const categories = chart.points.map((point) => String(point.x));
  const values = chart.points.map((point) => point.y);

  const option = {
    grid: { left: 8, right: 16, top: 16, bottom: 8, containLabel: true },
    tooltip: { trigger: "axis" },
    xAxis: {
      type: "category",
      data: categories,
      // The revived callback belongs under `formatter`. Handing it to
      // `axisLabel` directly makes the whole option invalid and the category
      // labels silently vanish, which leaves a bar chart nobody can read.
      axisLabel: {
        formatter: { function: "truncateLabel(value, 14)" },
        rotate: categories.length > 8 ? 35 : 0,
        hideOverlap: true,
      },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      // The caption above already names the measure; repeating it here only
      // collides with the title.
      axisLabel: { formatter: { function: "compactAxis(value)" } },
      splitLine: { lineStyle: { opacity: 0.25 } },
    },
    series: [
      chart.type === "line"
        ? { type: "line", data: values, smooth: false, showSymbol: categories.length <= 40 }
        : { type: "bar", data: values, barMaxWidth: 46 },
    ],
  };

  return (
    <figure className="mt-4 rounded-lg border border-line bg-raised p-3">
      <figcaption className="mb-1 px-1 text-[12.5px] text-muted">{chart.title}</figcaption>
      <Suspense
        fallback={<div className="h-[260px] animate-pulse rounded bg-surface" aria-hidden />}
      >
        <EChart option={option} height={260} label={chart.title} />
      </Suspense>
    </figure>
  );
}
