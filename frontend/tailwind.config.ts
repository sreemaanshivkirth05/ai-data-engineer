import type { Config } from "tailwindcss";

const token = (name: string) => `hsl(var(--${name}) / <alpha-value>)`;

export default {
  darkMode: ["class", '[data-theme="dark"]'],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: token("bg"), surface: token("surface"), raised: token("raised"),
        line: token("line"), fg: token("fg"), muted: token("muted"),
        brand: token("brand"), "brand-fg": token("brand-fg"),
        ok: token("ok"), warn: token("warn"), bad: token("bad")
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ['"IBM Plex Mono"', "ui-monospace", "SFMono-Regular", "monospace"]
      },
      fontSize: { "2xs": ["11px", "16px"] },
      keyframes: {
        shimmer: { "100%": { transform: "translateX(100%)" } },
        sweep: { "0%": { transform: "translateX(-100%)" }, "100%": { transform: "translateX(350%)" } }
      },
      animation: { sweep: "sweep 1.6s ease-in-out infinite" }
    }
  },
  plugins: []
} satisfies Config;
