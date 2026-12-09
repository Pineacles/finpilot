"use client";

import { useParams } from "next/navigation";
import { CategoryScreen } from "@/components/categories/category-screen";

export default function CategoryPage() {
  const { id } = useParams<{ id: string }>();
  return <CategoryScreen id={id} />;
}
