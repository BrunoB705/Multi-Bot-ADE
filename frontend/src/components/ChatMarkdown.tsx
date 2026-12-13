"use client";

import { Children, cloneElement, isValidElement, ReactNode, useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { getAgentColor } from "@/lib/agentColors";
import { parseMentionSegments } from "@/lib/mentions";

interface ChatMarkdownProps {
  content: string;
  agentSlugs?: string[];
}

function renderTextWithMentions(
  text: string,
  knownSlugs?: ReadonlySet<string>
): ReactNode {
  const segments = parseMentionSegments(text, knownSlugs);
  if (segments.length === 1 && segments[0].type === "text") {
    return text;
  }
  return segments.map((seg, idx) => {
    if (seg.type === "text") {
      return <span key={idx}>{seg.value}</span>;
    }
    const color = getAgentColor(seg.slug);
    return (
      <span
        key={idx}
        data-mention-slug={seg.slug}
        className={`inline-flex items-center rounded-full border px-1.5 py-0.25 font-mono text-[0.85em] font-medium align-baseline ${color.chip}`}
      >
        {seg.value}
      </span>
    );
  });
}

function highlightMentionsInChildren(
  children: ReactNode,
  knownSlugs?: ReadonlySet<string>
): ReactNode {
  return Children.map(children, (child) => {
    if (typeof child === "string") {
      return renderTextWithMentions(child, knownSlugs);
    }
    if (isValidElement<{ children?: ReactNode }>(child)) {
      // Do not alter mentions inside inline code, code blocks, or links
      if (child.type === "code" || child.type === "pre" || child.type === "a") {
        return child;
      }
      if (child.props.children !== undefined) {
        return cloneElement(child, {
          children: highlightMentionsInChildren(child.props.children, knownSlugs),
        });
      }
    }
    return child;
  });
}

export function ChatMarkdown({ content, agentSlugs }: ChatMarkdownProps) {
  const knownSlugs = useMemo(
    () =>
      agentSlugs && agentSlugs.length > 0
        ? new Set(agentSlugs.map((s) => s.toLowerCase()))
        : undefined,
    [agentSlugs]
  );

  const decorate = (children: ReactNode) =>
    highlightMentionsInChildren(children, knownSlugs);

  const safeContent = useMemo(
    () =>
      // Evita que una respuesta numérica suelta como "4." se parsee como lista ordenada vacía (<ol start="4"><li></li></ol>)
      content.replace(/^(\s*\d+)\.(\s*)$/gm, "$1\\.$2"),
    [content]
  );

  return (
    <div className="space-y-2 leading-relaxed break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          p: ({ children }) => <p className="whitespace-pre-wrap">{decorate(children)}</p>,
          strong: ({ children }) => (
            <strong className="font-bold text-foreground">{decorate(children)}</strong>
          ),
          em: ({ children }) => <em className="italic">{decorate(children)}</em>,
          ul: ({ children }) => (
            <ul className="list-disc pl-5 space-y-1">{children}</ul>
          ),
          ol: ({ children, start }) => (
            <ol start={start} className="list-decimal pl-5 space-y-1">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="leading-relaxed">{decorate(children)}</li>,
          h1: ({ children }) => (
            <h3 className="text-base font-bold text-foreground pt-1">{decorate(children)}</h3>
          ),
          h2: ({ children }) => (
            <h4 className="text-sm font-bold text-foreground pt-1">{decorate(children)}</h4>
          ),
          h3: ({ children }) => (
            <h5 className="text-sm font-semibold text-foreground pt-0.5">{decorate(children)}</h5>
          ),
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-accent pl-3 text-secondary italic">
              {decorate(children)}
            </blockquote>
          ),
          code: ({ className, children }) => {
            const isBlock = Boolean(className);
            if (isBlock) {
              return (
                <code className="block font-mono text-xs bg-slate-900 text-slate-100 rounded-xl p-3 overflow-x-auto">
                  {children}
                </code>
              );
            }
            return (
              <code className="font-mono text-xs bg-elevated border border-border-subtle rounded-md px-1.5 py-0.5 text-foreground">
                {children}
              </code>
            );
          },
          pre: ({ children }) => <pre className="my-2">{children}</pre>,
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-accent underline hover:text-accent-hover"
            >
              {children}
            </a>
          ),
        }}
      >
        {safeContent}
      </ReactMarkdown>
    </div>
  );
}
