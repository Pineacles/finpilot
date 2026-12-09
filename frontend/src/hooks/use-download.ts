"use client";

import { useCallback, useRef, useState } from "react";
import { exportErrorMessage, filenameFrom } from "@/lib/export";

export type DownloadState =
  | { status: "idle" }
  | { status: "busy"; bytes: number }
  | { status: "done"; name: string; bytes: number }
  | { status: "error"; message: string };

/** Downloads a file the backend streams (the export routes) with the session cookie, counts the bytes
 *  as they arrive for a progress line, and hands the result to the browser as a file. A failed request
 *  is reported instead of saving an error page as a file; `start` resolves with the final state. */
export function useDownload() {
  const [state, setState] = useState<DownloadState>({ status: "idle" });
  const running = useRef(false);

  const start = useCallback(async (url: string, fallbackName: string): Promise<DownloadState> => {
    if (running.current) return { status: "busy", bytes: 0 };
    running.current = true;
    setState({ status: "busy", bytes: 0 });
    try {
      const res = await fetch(url, { credentials: "same-origin" });
      if (!res.ok || !res.body) {
        const failed: DownloadState = { status: "error", message: exportErrorMessage(res.status) };
        setState(failed);
        return failed;
      }
      const reader = res.body.getReader();
      const chunks: Uint8Array<ArrayBuffer>[] = [];
      let bytes = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value as Uint8Array<ArrayBuffer>);
        bytes += value.byteLength;
        setState({ status: "busy", bytes });
      }
      const name = filenameFrom(res.headers.get("content-disposition"), fallbackName);
      const href = URL.createObjectURL(new Blob(chunks, { type: res.headers.get("content-type") ?? "application/octet-stream" }));
      const a = document.createElement("a");
      a.href = href;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(href), 10_000);
      const finished: DownloadState = { status: "done", name, bytes };
      setState(finished);
      return finished;
    } catch {
      const broken: DownloadState = { status: "error", message: "The connection broke before the file was complete. Try again." };
      setState(broken);
      return broken;
    } finally {
      running.current = false;
    }
  }, []);

  return { state, start };
}
