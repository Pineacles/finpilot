import { Construction } from "lucide-react";
import { EmptyState } from "@/components/fp/empty-state";

/** Route that exists so the shell can link to it; the named screen package fills it in. */
export function PlaceholderScreen({ title, description }: { title: string; description: string }) {
  return <EmptyState icon={Construction} title={title} description={description} />;
}
