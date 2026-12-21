import { useState } from "react";
import { AlertTriangle, Check, Hand, X } from "lucide-react";
import type { ApprovalView } from "../generated/protocol";
import { t } from "../i18n";

interface Props {
  approval: ApprovalView | null;
  humanReason: string;
  onApprove: (callId: string) => void;
  onReject: (reason: string) => void;
  onHumanRespond: (text: string) => void;
}

export function ApprovalBanner({
  approval,
  humanReason,
  onApprove,
  onReject,
  onHumanRespond,
}: Props) {
  const [reply, setReply] = useState("");

  if (approval) {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warn/45 bg-warn/10 px-4 py-3 text-sm"
      >
        <div className="flex items-start gap-2.5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          <div>
            <div className="font-semibold text-ink">
              {t("Approval Required:")} <code className="font-mono text-accent">{approval.tool}</code> ({approval.risk} risk)
            </div>
            <div className="mt-0.5 text-xs text-ink-secondary">{approval.reason}</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => onApprove(approval.call_id)}
            className="inline-flex items-center gap-1 rounded-lg bg-ok px-3.5 py-1.5 text-xs font-semibold text-white hover:opacity-90"
          >
            <Check className="h-3.5 w-3.5" /> {t("Approve")}
          </button>
          <button
            type="button"
            onClick={() => onReject("Rejected by operator")}
            className="inline-flex items-center gap-1 rounded-lg bg-bad px-3.5 py-1.5 text-xs font-semibold text-white hover:opacity-90"
          >
            <X className="h-3.5 w-3.5" /> {t("Reject")}
          </button>
        </div>
      </div>
    );
  }

  if (humanReason) {
    return (
      <div
        role="alert"
        className="space-y-2.5 rounded-xl border border-accent/45 bg-accent-soft px-4 py-3 text-sm"
      >
        <div className="flex items-center gap-2 font-semibold text-ink">
          <Hand className="h-4 w-4 text-accent" />
          {t("Human Intervention Requested")}
        </div>
        <div className="text-xs text-ink-secondary">{humanReason}</div>
        <div className="flex gap-2">
          <input
            value={reply}
            onChange={(e) => setReply(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && reply.trim()) {
                onHumanRespond(reply.trim());
                setReply("");
              }
            }}
            placeholder={t("Resolve blocker (e.g. captcha solved) and send instructions to resume...")}
            className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-1.5 text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          <button
            type="button"
            onClick={() => {
              if (!reply.trim()) return;
              onHumanRespond(reply.trim());
              setReply("");
            }}
            className="rounded-lg bg-accent px-4 py-1.5 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
          >
            {t("Resume")}
          </button>
        </div>
      </div>
    );
  }

  return null;
}
