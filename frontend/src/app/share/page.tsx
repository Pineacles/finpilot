"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FileText, Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState } from "@/components/fp/empty-state";
import { CardHeading } from "@/components/fp/card-heading";
import { readSharedFiles } from "@/lib/share-stash";

// Landing page of the share target. The service worker parked the shared file in Cache Storage;
// when it is there this page hands over to the import screen, which reads the same stash. Without
// the worker (not installed yet) only the file name arrives, and the file has to be chosen again.

function ShareContent() {
  const params = useSearchParams();
  const router = useRouter();
  const [state, setState] = useState<"checking" | "none">("checking");
  const fallbackName = params.get("name");

  useEffect(() => {
    let alive = true;
    readSharedFiles()
      .then((f) => {
        if (!alive) return;
        if (f.length > 0) router.replace("/import?shared=1");
        else setState("none");
      })
      .catch(() => alive && setState("none"));
    return () => {
      alive = false;
    };
  }, [router]);

  if (state === "checking") return <p className="type-meta text-muted-foreground" role="status">Opening the shared file&hellip;</p>;

  if (!fallbackName) {
    return (
      <EmptyState
        icon={Share2}
        title="No shared file received"
        description="Share a bank statement to FinPilot from another app and it opens here."
        action={<Button nativeButton={false} render={<Link href="/import" />}>Import a statement</Button>}
      />
    );
  }

  return (
    <Card className="max-w-xl">
      <CardHeading icon={Share2} title="File received" description="The file itself could not be kept, so choose it again to import it." />
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-center gap-3 rounded-lg bg-muted px-3 py-2.5">
          <FileText className="size-5 text-muted-foreground" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate text-[14px] font-[580]" translate="no">{fallbackName}</span>
        </div>
        <div><Button nativeButton={false} render={<Link href="/import" />}>Choose the file</Button></div>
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
