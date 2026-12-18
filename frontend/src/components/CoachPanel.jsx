import { useState, useEffect } from "react";
import ProviderBadge from "./ProviderBadge";
import GuardrailWarning from "./GuardrailWarning";

const QUICK = [
  "What should I improve for this role?",
  "Which parts of my resume best match this job?",
  "What important skills or experience are missing?",
];

export default function CoachPanel({ isOpen, onClose, onAsk, defaultJD }) {
  const [jd, setJd] = useState(defaultJD || "");
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (isOpen && !jd && defaultJD) setJd(defaultJD);
  }, [isOpen, defaultJD]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!isOpen) return null;

  const ask = async (q) => {
    const text = (q ?? question).trim();
    if (!text || !jd.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const response = await onAsk(jd.trim(), text);
      setTurns((prev) => [...prev, { question: text, response }]);
      setQuestion("");
    } catch (err) {
      setError(err.message || "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="jdm-overlay" onClick={onClose}>
      <div className="jdm-modal ai-wide" onClick={(e) => e.stopPropagation()}>
        <div className="jdm-header">
          <div>
            <h2 className="jdm-title">Resume Coach</h2>
            <p className="ai-muted">
              Answers come only from your resume and the job description, with citations. Each question is
              answered on its own and nothing is saved.
            </p>
          </div>
          <button className="jdm-close" onClick={onClose} aria-label="Close">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className="jdm-body">
          <label className="ai-label" htmlFor="coach-jd">Job description</label>
          <textarea
            id="coach-jd"
            className="jdm-textarea ai-jd-input"
            placeholder="Paste the job description here..."
            value={jd}
            onChange={(e) => setJd(e.target.value)}
            disabled={busy}
          />

          <div className="ai-chip-row">
            {QUICK.map((q) => (
              <button key={q} className="jdm-history-chip" onClick={() => ask(q)} disabled={busy || !jd.trim()}>
                {q}
              </button>
            ))}
          </div>

          {turns.map((t, i) => (
            <div key={i} className="ai-turn">
              <p className="ai-turn-q">{t.question}</p>
              <GuardrailWarning report={t.response.guardrails} />
              <div className="ai-turn-a">
                <p>{t.response.answer}</p>
                {t.response.answered_question === false && (
                  <p className="ai-note">This is a rule-based summary and does not answer your exact question.</p>
                )}
                {t.response.warnings?.map((w, k) => (
                  <p key={k} className="ai-note">{w}</p>
                ))}
                {t.response.suggestions?.length > 0 && (
                  <ul className="ai-suggest">
                    {t.response.suggestions.map((s, k) => (
                      <li key={k}>{s}</li>
                    ))}
                  </ul>
                )}
                {t.response.citations?.length > 0 && (
                  <div className="ai-cites">
                    <p className="ai-cites-title">From your resume</p>
                    {t.response.citations.map((c) => (
                      <blockquote key={c.chunk_id} className="ai-snippet">
                        <span className="ai-snippet-id">{c.chunk_id}</span> {c.text}
                      </blockquote>
                    ))}
                  </div>
                )}
                <ProviderBadge provider={t.response.provider} meta={t.response.meta} small />
              </div>
            </div>
          ))}

          {error && <p className="jdm-error">{error}</p>}

          <div className="ai-ask-row">
            <input
              className="ai-input"
              type="text"
              maxLength={500}
              placeholder="Ask about your resume for this role..."
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && ask()}
              disabled={busy}
            />
            <button className="jdm-generate-btn ai-ask-btn" onClick={() => ask()} disabled={busy || !question.trim() || !jd.trim()}>
              {busy ? <span className="jdm-spinner" /> : "Ask"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
