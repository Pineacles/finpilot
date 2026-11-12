"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FileText, Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState } from "@/components/fp/empty-state";
import { CardHeading } from "@/components/fp/card-heading";
import { readSharedFiles, type SharedFile } from "@/lib/share-stash";

// Stub landing page for the share target. It shows the received file name(s). Handing the file
// to the import flow comes with the import screen package: it reads the same stash
// (readSharedFiles) and clears it when done.

function fileSize(bytes: number): string {
  return bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function ShareContent() {
  const params = useSearchParams();
  const [files, setFiles] = useState<SharedFile[] | null>(null);
  const fallbackName = params.get("name");

  useEffect(() => {
    let alive = true;
    readSharedFiles()
      .then((f) => alive && setFiles(f))
      .catch(() => alive && setFiles([]));
    return () => {
      alive = false;
    };
  }, []);

  const names = files && files.length > 0 ? files.map((f) => ({ name: f.name, detail: fileSize(f.size) })) : fallbackName ? [{ name: fallbackName, detail: "" }] : [];

  if (files === null) return <p className="type-meta text-muted-foreground" role="status">Loading&hellip;</p>;

  if (names.length === 0) {
    return (
      <EmptyState
        icon={Share2}
        title="No shared file received"
        description="Share a bank statement to FinPilot from another app and it appears here."
        action={<Button render={<Link href="/transactions?import=1" />}>Import a statement</Button>}
      />
    );
  }

  return (
    <Card className="max-w-xl">
      <CardHeading icon={Share2} title="Received" description="This file is ready for the import flow." />
      <CardContent>
        <ul className="flex flex-col gap-2">
          {names.map((n, i) => (
            <li key={i} className="flex items-center gap-3 rounded-lg bg-muted px-3 py-2.5">
              <FileText className="size-5 text-muted-foreground" aria-hidden="true" />
              <span className="min-w-0 flex-1 truncate text-[14px] font-[580]" translate="no">{n.name}</span>
              {n.detail && <span className="type-meta text-muted-foreground tabular-nums">{n.detail}</span>}
            </li>
          ))}
        </ul>
        {params.get("kept") === "0" && (
          <p className="mt-3 type-meta text-muted-foreground">
            The file was not stored. Install the app and share it again, or choose it from Import a statement.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

export default function SharePage() {
  return (
    <Suspense fallback={null}>
      <ShareContent />
    </Suspense>
  );
}
