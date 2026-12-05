import { useRef, useState } from "react";
import { FileSpreadsheet, UploadCloud, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { fmtBytesKb } from "@/lib/format";

export const ACCEPTED = ".csv,.tsv,.xlsx,.json,.jsonl,.ndjson,.parquet";

export function Dropzone({ file, onFile, disabled, hint }: {
  file: File | null; onFile: (f: File | null) => void; disabled?: boolean; hint?: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  if (file) {
    return (
      <div className="flex items-center gap-3 rounded-md border border-line bg-bg px-4 py-3">
        <FileSpreadsheet className="size-5 shrink-0 text-brand" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium">{file.name}</p>
          <p className="num text-2xs text-muted">{fmtBytesKb(file.size / 1024)}</p>
        </div>
        <button type="button" disabled={disabled} onClick={() => onFile(null)} aria-label="Remove selected file"
          className="rounded p-1.5 text-muted hover:bg-raised hover:text-fg disabled:opacity-50">
          <X className="size-4" />
        </button>
      </div>
    );
  }
  return (
    <div
      onDragOver={e => { e.preventDefault(); if (!disabled) setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={e => {
        e.preventDefault(); setOver(false);
        const f = e.dataTransfer.files?.[0];
        if (f && !disabled) onFile(f);
      }}
      className={cn("rounded-md border border-dashed px-4 py-8 text-center transition-colors",
        over ? "border-brand bg-brand/5" : "border-line hover:border-muted/60")}
    >
      <UploadCloud className="mx-auto size-6 text-muted" aria-hidden="true" />
      <p className="mt-2 text-sm">
        Drop a dataset here or{" "}
        <button type="button" disabled={disabled} onClick={() => input.current?.click()}
          className="font-medium text-brand underline underline-offset-2">browse files</button>
      </p>
      <p className="mt-1 text-2xs text-muted">{hint ?? "CSV, TSV, XLSX, JSON, JSONL or Parquet, up to 100 MB"}</p>
      <input ref={input} type="file" accept={ACCEPTED} className="sr-only" tabIndex={-1}
        onChange={e => { onFile(e.target.files?.[0] ?? null); e.target.value = ""; }} />
    </div>
  );
}
