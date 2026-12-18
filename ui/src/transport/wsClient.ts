import type { ClientCommand, ServerMessage } from "../generated/protocol";
import { useAppStore } from "../store/useAppStore";

export class NanoTaskWSClient {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private retryDelay = 500;
  private closed = false;
  private token: string;

  constructor(token: string) {
    this.token = token;
  }

  connect(): void {
    this.closed = false;
    const store = useAppStore.getState();
    store.setConnectionState("connecting");

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const seq = store.snapshot.seq;
    const tokenPart = this.token ? `token=${encodeURIComponent(this.token)}&` : "";
    const url = `${proto}//${window.location.host}/ws?${tokenPart}last_seq=${seq}`;

    const ws = new WebSocket(url);
    this.ws = ws;

    ws.onopen = () => {
      this.retryDelay = 500;
      useAppStore.getState().setConnectionState("connected");
      this.sendTelemetry();
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as ServerMessage;
        if (msg.type === "debug.action") {
          const reqId = String(msg.payload.request_id ?? "");
          const action = (msg.payload.action ?? {}) as Record<string, unknown>;
          const ack = useAppStore.getState().executeDebugAction(action);
          this.send({ type: "debug.action_ack", request_id: reqId, payload: ack });
          return;
        }
        useAppStore.getState().applyServerMessage(msg);
      } catch (err) {
        useAppStore.getState().recordConsoleError(`WS parse error: ${String(err)}`);
      }
    };

    ws.onclose = () => {
      useAppStore.getState().setConnectionState("disconnected");
      if (!this.closed) {
        this.reconnectTimer = window.setTimeout(() => {
          this.retryDelay = Math.min(this.retryDelay * 1.5, 5000);
          this.connect();
        }, this.retryDelay);
      }
    };
  }

  send(cmd: ClientCommand): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(cmd));
    }
  }

  sendTelemetry(): void {
    const s = useAppStore.getState();
    this.send({
      type: "debug.telemetry",
      payload: {
        url: window.location.href,
        active_panel: s.activePanel,
        active_run_id: s.snapshot.active_run_id,
        client_seq: s.snapshot.seq,
        window_errors: s.windowErrors,
        console_errors: s.consoleErrors,
        store_summary: {
          run_count: Object.keys(s.snapshot.runs).length,
          host_count: s.snapshot.hosts.length,
          connection_state: s.connectionState,
        },
      },
    });
  }

  close(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
    }
    this.ws?.close();
    this.ws = null;
  }
}
