import { useAppStore } from "../store/useAppStore";
import type { NanoTaskWSClient } from "../transport/wsClient";

/**
 * Installs lightweight AI Debug Bridge hooks:
 * - Captures window.onerror & unhandledrejection into store ring buffer (immediate push)
 * - Throttles routine store telemetry updates (max once per 400ms) so high-speed streaming never floods WS
 */
export function installDebugBridge(client: NanoTaskWSClient | null): () => void {
  let timer: number | null = null;

  const scheduleTelemetry = () => {
    if (!client || timer !== null) return;
    timer = window.setTimeout(() => {
      timer = null;
      client.sendTelemetry();
    }, 400);
  };

  const onError = (ev: ErrorEvent) => {
    useAppStore.getState().recordWindowError(ev.message || "unknown window error");
    client?.sendTelemetry();
  };
  const onRejection = (ev: PromiseRejectionEvent) => {
    useAppStore.getState().recordWindowError(`UnhandledRejection: ${String(ev.reason)}`);
    client?.sendTelemetry();
  };

  window.addEventListener("error", onError);
  window.addEventListener("unhandledrejection", onRejection);

  const unsubscribe = useAppStore.subscribe(() => {
    scheduleTelemetry();
  });

  return () => {
    window.removeEventListener("error", onError);
    window.removeEventListener("unhandledrejection", onRejection);
    if (timer !== null) {
      window.clearTimeout(timer);
    }
    unsubscribe();
  };
}
