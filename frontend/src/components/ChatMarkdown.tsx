"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

interface ChatMarkdownProps {
  content: string;
}

export function ChatMarkdown({ content }: ChatMarkdownProps) {
  return (
    <div className="space-y-2 leading-relaxed break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          p: ({ children }) => <p className="whitespace-pre-wrap">{children}</p>,
          strong: ({ children }) => (
            <strong className="font-bold text-foreground">{children}</strong>
          ),
          em: ({ children }) => <em className="italic">{children}</em>,
          ul: ({ children }) => (
            <ul className="list-disc pl-5 space-y-1">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal pl-5 space-y-1">{children}</ol>
          ),
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          h1: ({ children }) => (
            <h3 className="text-base font-bold text-foreground pt-1">{children}</h3>
          ),
          h2: ({ children }) => (
            <h4 className="text-sm font-bold text-foreground pt-1">{children}</h4>
          ),
          h3: ({ children }) => (
            <h5 className="text-sm font-semibold text-foreground pt-0.5">{children}</h5>
          ),
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-accent pl-3 text-secondary italic">
              {children}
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
        {content}
      </ReactMarkdown>
    </div>
  );
}
