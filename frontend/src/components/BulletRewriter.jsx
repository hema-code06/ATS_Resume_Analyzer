import { useState } from "react";
import ProviderBadge from "./ProviderBadge";
import GuardrailWarning from "./GuardrailWarning";

const PLACEHOLDER = "[add real number]";
const MAX = 400;

function Highlighted({ text }) {
  const parts = text.split(PLACEHOLDER);
  return parts.map((part, i) => (
    <span key={i}>
      {part}
      {i < parts.length - 1 && <mark className="ai-placeholder">{PLACEHOLDER}</mark>}
    </span>
  ));
}

export default function BulletRewriter({ isOpen, onClose, onRewrite }) {
  const [bullet, setBullet] = useState("");
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);

  if (!isOpen) return null;

  const run = async () => {
    if (!bullet.trim() || busy) return;
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      setResult(await onRewrite(bullet.trim()));
    } catch (err) {
      setError(err.message || "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(result.rewrite);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="jdm-overlay" onClick={onClose}>
      <div className="jdm-modal" onClick={(e) => e.stopPropagation()}>
        <div className="jdm-header">
          <div>
            <h2 className="jdm-title">Bullet Rewriter</h2>
            <p className="ai-muted">
              Stronger verbs and clearer impact, without inventing facts. Where a number would help you will
              see {PLACEHOLDER} - fill in only a real figure.
            </p>
          </div>
          <button className="jdm-close" onClick={onClose} aria-label="Close">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className="jdm-body">
          <textarea
            className="jdm-textarea ai-bullet-input"
            placeholder="Paste one resume bullet, e.g. Worked on REST APIs for the billing team"
            value={bullet}
            maxLength={MAX}
            onChange={(e) => setBullet(e.target.value)}
            disabled={busy}
          />
          <p className="ai-counter">{bullet.length}/{MAX}</p>
          {error && <p className="jdm-error">{error}</p>}
          <button className="jdm-generate-btn" onClick={run} disabled={busy || !bullet.trim()}>
            {busy ? (
              <>
                <span className="jdm-spinner" /> Rewriting...
              </>
            ) : (
              "Rewrite bullet"
            )}
          </button>

          {result && (
            <div className="ai-rewrite">
              <GuardrailWarning report={result.guardrails} />
              <p className="ai-label">Original</p>
              <p className="ai-rewrite-old">{result.original}</p>
              <p className="ai-label">Rewritten</p>
              <p className="ai-rewrite-new">
                <Highlighted text={result.rewrite} />
              </p>
              {result.placeholders > 0 && (
                <p className="ai-note">
                  Replace {PLACEHOLDER} with a real number you can back up, or delete it. Nothing was invented.
                </p>
              )}
              {result.notes?.length > 0 && (
                <ul className="ai-suggest">
                  {result.notes.map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              )}
              {result.warnings?.map((w, i) => (
                <p key={i} className="ai-note">{w}</p>
              ))}
              <div className="ai-rewrite-foot">
                <ProviderBadge provider={result.provider} meta={result.meta} small />
                <button className="jdm-edit-btn" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
