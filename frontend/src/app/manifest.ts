import type { MetadataRoute } from "next";
import { THEME_COLORS } from "@/lib/theme";

// Web app manifest. Colours come from the theme tokens (light background and the dark one for
// the splash). share_target lets the OS share sheet send a statement file to FinPilot: the
// service worker receives the POST and /share shows what arrived.
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "FinPilot",
    short_name: "FinPilot",
    description: "Finance and portfolio dashboard",
    start_url: "/",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    background_color: THEME_COLORS.light,
    theme_color: THEME_COLORS.light,
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
      { src: "/icons/icon.svg", sizes: "any", type: "image/svg+xml", purpose: "any" },
    ],
    share_target: {
      action: "/share-target",
      method: "POST",
      enctype: "multipart/form-data",
      params: {
        files: [
          {
            name: "statement",
            accept: [".csv", ".tsv", ".xml", ".pdf", "text/csv", "text/tab-separated-values", "application/xml", "text/xml", "application/pdf"],
          },
        ],
      },
    },
  } as MetadataRoute.Manifest;
}
