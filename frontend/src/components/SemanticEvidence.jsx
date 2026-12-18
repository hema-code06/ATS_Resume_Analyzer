// "Evidence from resume" tab: per-requirement closest resume passage, similarity and status.
// `state` is { status: idle | loading | error | done, result?, error? } owned by JDMatchModal.
import ProviderBadge from "./ProviderBadge";
import GuardrailWarning from "./GuardrailWarning";

const STATUS_LABEL = { strong: "Strong", partial: "Partial", missing: "Missing" };

export default function SemanticEvidence({ state, onLoad }) {
  if (state.status === "idle") {
    return (
      <div className="ai-evidence-start">
        <p className="ai-muted">
          Compare each requirement in the job description with the closest passage in your resume,
          using AI embeddings. Nothing is stored.
        </p>
        <button className="jdm-generate-btn" onClick={onLoad}>Find evidence in my resume</button>
      </div>
    );
  }
  if (state.status === "loading") {
    return (
      <p className="ai-muted ai-center">
        <span className="jdm-spinner ai-spinner-dark" /> Comparing requirements with your resume...
      </p>
    );
  }
  if (state.status === "error") {
    return (
      <div>
        <p className="jdm-error">{state.error}</p>
        <button className="jdm-edit-btn" onClick={onLoad}>Try again</button>
      </div>
    );
  }

  const r = state.result;
  return (
    <div className="ai-evidence">
      <GuardrailWarning report={r.guardrails} />
      <div className="ai-evidence-head">
        <div>
          <p className="ai-evidence-score">
            {r.score}% <span>requirement coverage</span>
          </p>
          <p className="ai-muted">
            {r.counts.strong} strong · {r.counts.partial} partial · {r.counts.missing} missing
          </p>
        </div>
        <ProviderBadge provider={r.provider} meta={r.meta} />
      </div>
      {r.fallback_reason && <p className="ai-note">{r.fallback_reason}</p>}

      {r.requirements.length === 0 && (
        <p className="ai-muted">No requirements could be extracted from this job description.</p>
      )}

      <ul className="ai-req-list">
        {r.requirements.map((q) => (
          <li key={q.id} className={`ai-req ai-req--${q.status}`}>
            <div className="ai-req-top">
              <span className={`ai-pill ai-pill--${q.status}`}>{STATUS_LABEL[q.status]}</span>
              {q.similarity != null && (
                <span className="ai-sim">similarity {Math.round(q.similarity * 100)}%</span>
              )}
              <span className="ai-src">{q.source === "semantic" ? "AI embeddings" : "rule-based"}</span>
            </div>
            <p className="ai-req-text">{q.requirement}</p>
            {q.snippet ? (
              <blockquote className="ai-snippet">
                <span className="ai-snippet-id">{q.snippet.chunk_id}</span> {q.snippet.text}
                {q.status === "missing" && <em> (closest passage, weak match)</em>}
              </blockquote>
            ) : (
              <p className="ai-muted">No matching passage found in your resume.</p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
