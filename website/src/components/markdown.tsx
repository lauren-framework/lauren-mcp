"use client";

import { Check, Copy } from "lucide-react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";
import { useState } from "react";
import "highlight.js/styles/github-dark.css";

/**
 * Markdown renderer for the documentation pages. GitHub-flavored markdown
 * plus syntax highlighting for fenced code blocks. Heading overrides add
 * GitHub-compatible anchor ids so the table of contents and the docs'
 * own cross-reference anchors work unchanged.
 */
const components = {
  h1: ({ children }: React.HTMLAttributes<HTMLHeadingElement>) => (
    <h1 className="mt-10 mb-6 scroll-mt-24 text-2xl sm:text-3xl font-bold tracking-tight first:mt-0">
      {children}
    </h1>
  ),
  h2: ({ children }: React.HTMLAttributes<HTMLHeadingElement>) => (
    <h2
      id={slugFromChildren(children)}
      className="border-border mt-10 mb-4 scroll-mt-24 border-b pb-2 text-xl font-semibold sm:text-2xl tracking-tight first:mt-0"
    >
      {children}
    </h2>
  ),
  h3: ({ children }: React.HTMLAttributes<HTMLHeadingElement>) => (
    <h3
      id={slugFromChildren(children)}
      className="mt-8 mb-3 scroll-mt-24 text-xl font-semibold tracking-tight"
    >
      {children}
    </h3>
  ),
  h4: ({ children }: React.HTMLAttributes<HTMLHeadingElement>) => (
    <h4 className="mt-6 mb-2 text-lg font-semibold">{children}</h4>
  ),
  p: ({ children }: React.HTMLAttributes<HTMLParagraphElement>) => (
    <p className="text-foreground/90 my-4 leading-7 break-words">{children}</p>
  ),
  a: ({ href, children }: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a
      href={href}
      className="font-medium text-emerald-600 underline decoration-emerald-600/30 underline-offset-4 hover:decoration-emerald-600 dark:text-emerald-400 dark:decoration-emerald-400/30"
    >
      {children}
    </a>
  ),
  ul: ({ children }: React.HTMLAttributes<HTMLUListElement>) => (
    <ul className="my-4 list-disc space-y-2 pl-6">{children}</ul>
  ),
  ol: ({ children }: React.HTMLAttributes<HTMLOListElement>) => (
    <ol className="my-4 list-decimal space-y-2 pl-6">{children}</ol>
  ),
  li: ({ children }: React.HTMLAttributes<HTMLLIElement>) => (
    <li className="marker:text-muted-foreground leading-7 break-words">{children}</li>
  ),
  blockquote: ({ children }: React.HTMLAttributes<HTMLElement>) => (
    <blockquote className="text-muted-foreground my-4 border-l-4 border-emerald-500/60 bg-emerald-500/5 py-1 pr-2 pl-4 italic">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="border-border my-8" />,
  strong: ({ children }: React.HTMLAttributes<HTMLElement>) => (
    <strong className="text-foreground font-semibold">{children}</strong>
  ),
  table: ({ children }: React.HTMLAttributes<HTMLTableElement>) => (
    <div className="border-border my-6 overflow-x-auto rounded-lg border">
      <table className="w-full border-collapse text-sm">{children}</table>
    </div>
  ),
  thead: ({ children }: React.HTMLAttributes<HTMLTableSectionElement>) => (
    <thead className="bg-muted/60">{children}</thead>
  ),
  th: ({ children }: React.HTMLAttributes<HTMLTableCellElement>) => (
    <th className="border-border border-b px-3 py-2 text-left font-semibold sm:px-4 sm:py-2.5">
      {children}
    </th>
  ),
  td: ({ children }: React.HTMLAttributes<HTMLTableCellElement>) => (
    <td className="border-border/60 border-b px-3 py-2 align-top sm:px-4 sm:py-2.5 leading-6 last:border-b-0">
      {children}
    </td>
  ),
  pre: ({ children }: React.HTMLAttributes<HTMLPreElement>) => (
    <div className="group/code relative my-6">
      <pre className="markdown-code border-border overflow-x-auto rounded-lg border bg-zinc-950 p-3 sm:p-4 text-[13px] leading-6 text-zinc-100">
        {children}
      </pre>
      <CodeBlockCopyButton />
    </div>
  ),
  code: ({ className, children, ...props }: React.HTMLAttributes<HTMLElement>) => {
    const isBlock =
      typeof className === "string" &&
      (className.includes("language-") || className.includes("hljs"));
    if (isBlock) {
      return (
        <code className={className} {...props}>
          {children}
        </code>
      );
    }
    return (
      <code
        className="border-border/70 bg-muted text-foreground rounded-md border px-1.5 py-0.5 font-mono text-[0.85em]"
        {...props}
      >
        {children}
      </code>
    );
  },
};

/**
 * Per-code-block copy button. Reads the rendered code text from the DOM so
 * it copies exactly what is shown, annotation-free.
 */
function CodeBlockCopyButton() {
  const [copied, setCopied] = useState(false);

  const onClick = (event: React.MouseEvent<HTMLButtonElement>) => {
    const container = event.currentTarget.closest("div");
    const text = container?.querySelector("pre")?.textContent ?? "";
    const done = () => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(done, () => {});
    } else {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      document.body.removeChild(area);
      done();
    }
  };

  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Copy code block"
      className="absolute top-2 right-2 rounded-md border border-zinc-700/60 bg-zinc-900/80 p-1.5 text-zinc-400 opacity-0 transition-opacity group-hover/code:opacity-100 hover:bg-zinc-800 hover:text-zinc-100 focus-visible:opacity-100"
    >
      {copied ? (
        <Check className="size-3.5 text-emerald-400" />
      ) : (
        <Copy className="size-3.5" />
      )}
    </button>
  );
}

/** Mirror of the server-side slugifyHeading so ids match the TOC anchors. */
function slugify(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/[`*~]/g, "")
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .replace(/\s+/g, "-")
    .replace(/-+/g, "-");
}

function slugFromChildren(children: React.ReactNode): string {
  const text = flatten(children);
  return slugify(text);
}

function flatten(node: React.ReactNode): string {
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(flatten).join("");
  if (
    node &&
    typeof node === "object" &&
    "props" in (node as { props?: { children?: React.ReactNode } })
  ) {
    return flatten(
      (node as { props?: { children?: React.ReactNode } }).props?.children
    );
  }
  return "";
}

export function Markdown({ content }: { content: string }) {
  return (
    <div className="markdown-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeHighlight, { ignoreMissing: true }]]}
        components={components}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
