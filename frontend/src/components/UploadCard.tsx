import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { Button, Alert } from "@/components/ui/primitives";
import { Dropzone } from "@/components/ui/Dropzone";

export function UploadCard({ onDone }: { onDone?: () => void }) {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const upload = useMutation({
    mutationFn: (f: File) => api.uploadDataset(f),
    onSuccess: async () => {
      setFile(null);
      await qc.invalidateQueries({ queryKey: ["overview"] });
      toast.success("Dataset loaded. It is now available in every workspace.");
      onDone?.();
    }
  });
  return (
    <div className="space-y-3">
      <Dropzone file={file} onFile={setFile} disabled={upload.isPending} />
      {upload.isError && <Alert tone="bad" title="The file could not be loaded">{(upload.error as Error).message}</Alert>}
      <div className="flex justify-end">
        <Button variant="primary" disabled={!file || upload.isPending} onClick={() => file && upload.mutate(file)}>
          {upload.isPending ? "Reading file…" : "Use this dataset"}
        </Button>
      </div>
    </div>
  );
}
