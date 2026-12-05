import { useEffect, useRef, useState } from "react";
import { useTheme } from "@/hooks/useTheme";

/* The backend marks two formatter callbacks as {"function": "..."} strings.
   They are mapped to local implementations; arbitrary code is never evaluated. */
function truncateLabel(value: unknown, max = 18) {
  const s = String(value ?? "");
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}
function compactAxis(value: unknown) {
  const n = Number(value);
  if (Number.isNaN(n)) return String(value);
  const a = Math.abs(n);
  if (a >= 1e9) return (n / 1e9).toFixed(1) + "B";
  if (a >= 1e6) return (n / 1e6).toFixed(1) + "M";
  if (a >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}
function reviveFunction(source: string): ((v: unknown) => string) | undefined {
  const t = /truncateLabel\(\s*value\s*,\s*(\d+)\s*\)/.exec(source);
  if (t) { const max = Number(t[1]); return v => truncateLabel(v, max); }
  if (/compactAxis\(\s*value\s*\)/.test(source)) return compactAxis;
  return undefined;
}
export function reviveOption(option: unknown): unknown {
  if (Array.isArray(option)) return option.map(reviveOption);
  if (option && typeof option === "object") {
    const obj = option as Record<string, unknown>;
    if (typeof obj.function === "string") return reviveFunction(obj.function);
    return Object.fromEntries(Object.entries(obj).map(([k, v]) => [k, reviveOption(v)]));
  }
  return option;
}

function themed(theme: "dark" | "light") {
  const css = getComputedStyle(document.documentElement);
  const c = (n: string, a = 1) => `hsl(${css.getPropertyValue(`--${n}`).trim()} / ${a})`;
  return {
    color: [c("brand"), c("ok"), c("warn"), "#b58cf0", c("bad"), "#4cc9d9", "#e08fb8", "#9aa7b5"],
    backgroundColor: "transparent",
    textStyle: { fontFamily: '"IBM Plex Sans", sans-serif', color: c("muted") },
    title: { textStyle: { color: c("fg") } },
    legend: { textStyle: { color: c("muted") } },
    categoryAxis: { axisLine: { lineStyle: { color: c("line") } }, axisLabel: { color: c("muted") }, splitLine: { lineStyle: { color: c("line", 0.5) } } },
    valueAxis: { axisLine: { show: false }, axisLabel: { color: c("muted") }, splitLine: { lineStyle: { color: c("line", 0.6) } } },
    tooltip: { backgroundColor: c("surface"), borderColor: c("line"), textStyle: { color: c("fg") } },
    _mode: theme
  };
}

export default function EChart({ option, height = 320, label }: {
  option: Record<string, unknown>; height?: number; label: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const { theme } = useTheme();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let chart: import("echarts").ECharts | undefined;
    let observer: ResizeObserver | undefined;
    let cancelled = false;
    (async () => {
      try {
        const echarts = await import("echarts");
        if (cancelled || !ref.current) return;
        const name = `studio-${theme}`;
        echarts.registerTheme(name, themed(theme));
        chart = echarts.init(ref.current, name);
        const revived = reviveOption(option) as Record<string, unknown>;
        // The surrounding card already shows the title; avoid drawing it twice.
        delete revived.title;
        chart.setOption({ animationDuration: 400, ...revived });
        observer = new ResizeObserver(() => chart?.resize());
        observer.observe(ref.current);
      } catch {
        if (!cancelled) setFailed(true);
      }
    })();
    return () => { cancelled = true; observer?.disconnect(); chart?.dispose(); };
  }, [option, theme]);

  if (failed) return <p className="py-10 text-center text-xs text-muted">This chart could not be drawn.</p>;
  return <div ref={ref} role="img" aria-label={label} style={{ height }} className="w-full" />;
}
