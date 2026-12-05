import { useEffect, useId, useState } from "react";
import { Download, Copy } from "lucide-react";
import { toast } from "sonner";
import { Alert, Button } from "@/components/ui/primitives";
import { Skeleton } from "@/components/ui/primitives";
import { useTheme } from "@/hooks/useTheme";

/** Models often wrap diagrams in a fenced block; mermaid itself needs the bare source. */
export function cleanMermaid(source: string) {
  return source.replace(/^\s*```(?:mermaid)?\s*/i, "").replace(/```\s*$/, "").trim();
}

export default function Mermaid({ source }: { source: string }) {
  const id = "mmd-" + useId().replace(/[^a-zA-Z0-9]/g, "");
  const { theme } = useTheme();
  const [svg, setSvg] = useState("");
  const [error, setError] = useState("");
  const code = cleanMermaid(source);

  useEffect(() => {
    let cancelled = false;
    setSvg(""); setError("");
    (async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false, securityLevel: "strict",
          theme: theme === "dark" ? "dark" : "neutral",
          fontFamily: '"IBM Plex Sans", sans-serif'
        });
        const out = await mermaid.render(id, code);
        if (!cancelled) setSvg(out.svg);
      } catch (cause) {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Diagram syntax is invalid.");
        document.getElementById("d" + id)?.remove();
      }
    })();
    return () => { cancelled = true; };
  }, [code, theme, id]);

  const download = () => {
    const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "architecture-diagram.svg" });
    a.click(); URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-3">
      <div className="flex justify-end gap-2">
        <Button size="sm" onClick={() => { void navigator.clipboard.writeText(code); toast.success("Diagram source copied"); }}>
          <Copy className="size-3.5" /> Copy source
        </Button>
        <Button size="sm" disabled={!svg} onClick={download}><Download className="size-3.5" /> Download SVG</Button>
      </div>
      {error ? (
        <>
          <Alert tone="warn" title="The diagram could not be rendered">
            The model produced Mermaid syntax that does not parse. The source is shown below so you can fix or reuse it.
          </Alert>
          <pre className="overflow-x-auto rounded-md border border-line bg-raised p-4 font-mono text-xs leading-5">{code}</pre>
        </>
      ) : svg ? (
        <div className="overflow-auto rounded-md border border-line bg-surface p-4 [&_svg]:mx-auto [&_svg]:h-auto [&_svg]:max-w-full" dangerouslySetInnerHTML={{ __html: svg }} />
      ) : (
        <Skeleton className="h-72 w-full" />
      )}
    </div>
  );
}
