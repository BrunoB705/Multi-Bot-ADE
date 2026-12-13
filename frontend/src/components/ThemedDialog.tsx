"use client";

import { AlertTriangle, Pencil, X } from "lucide-react";
import { createContext, FormEvent, useCallback, useContext, useEffect, useRef, useState } from "react";

interface ConfirmOptions {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
}

interface PromptOptions {
  title: string;
  message?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmLabel?: string;
  cancelLabel?: string;
}

type DialogState =
  | {
      kind: "confirm";
      options: ConfirmOptions;
      resolve: (value: boolean) => void;
    }
  | {
      kind: "prompt";
      options: PromptOptions;
      resolve: (value: string | null) => void;
    };

interface DialogContextValue {
  confirm: (options: ConfirmOptions) => Promise<boolean>;
  prompt: (options: PromptOptions) => Promise<string | null>;
}

const DialogContext = createContext<DialogContextValue>({
  confirm: async () => false,
  prompt: async () => null,
});

export function ThemedDialogProvider({ children }: { children: React.ReactNode }) {
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [inputValue, setInputValue] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const confirmBtnRef = useRef<HTMLButtonElement | null>(null);

  const confirm = useCallback((options: ConfirmOptions) => {
    return new Promise<boolean>((resolve) => {
      setDialog({ kind: "confirm", options, resolve });
    });
  }, []);

  const prompt = useCallback((options: PromptOptions) => {
    setInputValue(options.defaultValue ?? "");
    return new Promise<string | null>((resolve) => {
      setDialog({ kind: "prompt", options, resolve });
    });
  }, []);

  const handleClose = useCallback(() => {
    if (!dialog) return;
    if (dialog.kind === "confirm") {
      dialog.resolve(false);
    } else {
      dialog.resolve(null);
    }
    setDialog(null);
  }, [dialog]);

  useEffect(() => {
    if (!dialog) return;
    if (dialog.kind === "prompt") {
      setTimeout(() => {
        inputRef.current?.focus();
        inputRef.current?.select();
      }, 0);
    } else {
      setTimeout(() => confirmBtnRef.current?.focus(), 0);
    }

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        handleClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [dialog, handleClose]);

  function handleConfirm() {
    if (!dialog || dialog.kind !== "confirm") return;
    dialog.resolve(true);
    setDialog(null);
  }

  function handlePromptSubmit(e: FormEvent) {
    e.preventDefault();
    if (!dialog || dialog.kind !== "prompt") return;
    dialog.resolve(inputValue);
    setDialog(null);
  }

  return (
    <DialogContext.Provider value={{ confirm, prompt }}>
      {children}

      {dialog && (
        <div
          data-dialog-overlay="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={handleClose}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="themed-dialog-title"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md rounded-2xl border border-border-strong bg-elevated p-5 shadow-2xl space-y-4 text-foreground"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                {dialog.kind === "confirm" && dialog.options.destructive ? (
                  <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-red-50 dark:bg-red-500/15 text-danger shrink-0">
                    <AlertTriangle className="h-4 w-4" aria-hidden="true" />
                  </span>
                ) : (
                  <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-accent/15 text-accent shrink-0">
                    <Pencil className="h-4 w-4" aria-hidden="true" />
                  </span>
                )}
                <h2 id="themed-dialog-title" className="text-sm font-semibold text-foreground">
                  {dialog.options.title}
                </h2>
              </div>
              <button
                type="button"
                aria-label="Cerrar diálogo"
                onClick={handleClose}
                className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            {dialog.options.message && (
              <p className="text-xs text-secondary leading-relaxed">
                {dialog.options.message}
              </p>
            )}

            {dialog.kind === "confirm" ? (
              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={handleClose}
                  className="rounded-xl border border-border-strong bg-surface px-4 py-2 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  {dialog.options.cancelLabel || "Cancelar"}
                </button>
                <button
                  ref={confirmBtnRef}
                  type="button"
                  onClick={handleConfirm}
                  className={
                    dialog.options.destructive
                      ? "rounded-xl bg-danger px-4 py-2 text-xs font-semibold text-white hover:opacity-90 transition-opacity cursor-pointer"
                      : "rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                  }
                >
                  {dialog.options.confirmLabel || "Confirmar"}
                </button>
              </div>
            ) : (
              <form onSubmit={handlePromptSubmit} className="space-y-4">
                <input
                  ref={inputRef}
                  aria-label={dialog.options.title}
                  value={inputValue}
                  onChange={(e) => setInputValue(e.target.value)}
                  placeholder={dialog.options.placeholder}
                  className="w-full rounded-xl border border-border-strong bg-input px-3.5 py-2.5 text-sm text-foreground placeholder:text-muted focus:border-accent"
                />
                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={handleClose}
                    className="rounded-xl border border-border-strong bg-surface px-4 py-2 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                  >
                    {dialog.options.cancelLabel || "Cancelar"}
                  </button>
                  <button
                    type="submit"
                    className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                  >
                    {dialog.options.confirmLabel || "Guardar"}
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}
    </DialogContext.Provider>
  );
}

export function useDialog() {
  return useContext(DialogContext);
}
