import { Suspense } from "react";
import { ImportFlow } from "@/components/import/import-flow";

export default function ImportPage() {
  return (
    <Suspense fallback={null}>
      <ImportFlow />
    </Suspense>
  );
}
