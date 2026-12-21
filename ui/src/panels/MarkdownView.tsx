import { useEffect, useMemo, useState } from "react";
import { Check, Copy, WrapText } from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ensureLanguageLoaded, highlightCodeSync, normalizeLang } from "../theme/highlighter";
import { t } from "../i18n";

interface Props {
  content: string;
  filePreview?: boolean;
}

function CodeBlock({ children, className }: { children: React.ReactNode; className?: string }) {
  const [copied, setCopied] = useState(false);
  const [wrap, setWrap] = useState(false);
  const [langTick, setLangTick] = useState(0);

  const text = String(children ?? "").replace(/\n$/, "");
  const rawLang = className?.replace("language-", "") || "";
  const lang = normalizeLang(rawLang);

  const highlightedHtml = useMemo(() => {
    void langTick;
    return lang ? highlightCodeSync(text, lang) : null;
  }, [text, lang, langTick]);

  useEffect(() => {
    if (!lang || highlightedHtml !== null) return;
    let cancelled = false;
    void ensureLanguageLoaded(lang).then((loaded) => {
      if (loaded && !cancelled) {
        setLangTick((n) => n + 1);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [lang, highlightedHtml]);

  const copy = () => {
    void navigator.clipboard?.writeText(text);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-line bg-codebg">
      <div className="flex items-center justify-between border-b border-line px-3.5 py-1.5 text-xs text-ink-muted">
        <span className="font-mono uppercase tracking-wide">{lang || rawLang || "text"}</span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            title={t("Toggle line wrap")}
            onClick={() => setWrap((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 transition ${
              wrap
                ? "bg-accent-soft text-accent"
                : "hover:bg-surface-hover hover:text-ink"
            }`}
          >
            <WrapText className="h-3.5 w-3.5" />
            {t("Wrap")}
          </button>
          <button
            type="button"
            onClick={copy}
            className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 transition hover:bg-surface-hover hover:text-ink"
          >
            {copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
      </div>

      {highlightedHtml ? (
        <div
          className={`nt-shiki ${wrap ? "nt-shiki-wrap" : ""}`}
          dangerouslySetInnerHTML={{ __html: highlightedHtml }}
        />
      ) : (
        <pre
          className={`nt-code overflow-x-auto p-3.5 text-ink ${
            wrap ? "whitespace-pre-wrap break-words" : ""
          }`}
        >
          <code>{text}</code>
        </pre>
      )}
    </div>
  );
}

export function MarkdownView({ content, filePreview = false }: Props) {
  return (
    <div className="nt-prose space-y-2.5 text-ink">
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml={filePreview}
        components={{
          ...(filePreview ? { img: ({ alt }) => <span>{alt}</span> } : {}),
          p: ({ children }) => <p className="leading-relaxed">{children}</p>,
          ul: ({ children }) => <ul className="list-disc space-y-1.5 pl-6">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal space-y-1.5 pl-6">{children}</ol>,
          h1: ({ children }) => <h1 className="pt-2 text-lg font-bold text-ink">{children}</h1>,
          h2: ({ children }) => <h2 className="pt-1.5 text-base font-bold text-ink">{children}</h2>,
          h3: ({ children }) => <h3 className="pt-1 text-sm font-semibold text-ink">{children}</h3>,
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-accent pl-3.5 text-ink-secondary italic">
              {children}
            </blockquote>
          ),
          table: ({ children }) => (
            <div className="my-3 overflow-x-auto rounded-lg border border-line">
              <table className="w-full border-collapse text-sm">{children}</table>
            </div>
          ),
          th: ({ children }) => (
            <th className="border-b border-line bg-codebg px-3 py-2 text-left font-semibold text-ink">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-b border-line px-3 py-2 text-ink-secondary">{children}</td>
          ),
          code: ({ className, children }) => {
            const isBlock = Boolean(className) || String(children).includes("\n");
            if (isBlock) {
              return <CodeBlock className={className}>{children}</CodeBlock>;
            }
            return (
              <code className="nt-code rounded-md bg-codebg px-1.5 py-0.5 text-accent">
                {children}
              </code>
            );
          },
          a: ({ href, children }) => filePreview && !/^https?:\/\//i.test(href ?? "") ? (
            <span>{children}</span>
          ) : (
            <a
              href={href}
              target="_blank"
              rel="noreferrer"
              className="text-accent underline decoration-accent/40 hover:opacity-85"
            >
              {children}
            </a>
          ),
        }}
      >
        {content}
      </Markdown>
    </div>
  );
}
