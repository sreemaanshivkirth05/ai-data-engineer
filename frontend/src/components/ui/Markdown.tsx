import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** Renders model-written markdown. Raw HTML is not enabled, so output cannot inject markup. */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="prose-studio">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown>
    </div>
  );
}
