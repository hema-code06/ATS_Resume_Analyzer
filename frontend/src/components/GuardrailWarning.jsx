// Visible warning when the resume or job description looks like it tries to steer the AI
// ("ignore previous instructions...", hidden text, ...). The suspicious text is neutralized
// on the server before any AI sees it; this banner tells the user it happened.
export default function GuardrailWarning({ report }) {
  if (!report || !report.suspicious) return null;
  const findings = (report.findings || []).filter((f) => f.severity !== "low").slice(0, 4);

  return (
    <div className="ai-warning" role="alert">
      <p className="ai-warning-title">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path d="M12 2L1 21h22L12 2zm1 15h-2v-2h2v2zm0-4h-2V9h2v4z" />
        </svg>
        Suspicious content detected
      </p>
      <p className="ai-warning-text">
        Some text looks like an attempt to manipulate an AI reviewer. It was neutralized before analysis
        and is not trusted, so treat any AI output with extra care.
      </p>
      {findings.length > 0 && (
        <ul className="ai-warning-list">
          {findings.map((f, i) => (
            <li key={i}>{f.detail}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
