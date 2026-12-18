import { useState, useEffect } from "react";
import toast, { Toaster } from "react-hot-toast";
import "./App.css";
import UploadPage from "./pages/UploadPage";
import ResultsPage from "./pages/ResultsPage";
import { API_URL, MAX_UPLOAD_MB, postJSON, readError } from "./api";

function App() {
  const [currentPage, setCurrentPage] = useState("upload");
  const [analysisData, setAnalysisData] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [resumeFile, setResumeFile] = useState(null);

  useEffect(() => {
    fetch(`${API_URL}/`).catch(() => { });
  }, []);

  const handleUpload = async (file) => {
    if (!file) return;

    const validTypes = [
      "application/pdf",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "image/jpeg",
      "image/png",
    ];

    if (!validTypes.includes(file.type)) {
      toast.error("Invalid file type. Please upload PDF, DOCX, JPG, or PNG");
      return;
    }

    if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
      toast.error(`File is too large. The limit is ${MAX_UPLOAD_MB} MB.`);
      return;
    }

    setIsLoading(true);

    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await fetch(`${API_URL}/upload`, {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        throw new Error(await readError(response, "Analysis failed"));
      }

      const data = await response.json();

      setAnalysisData(data);
      setResumeFile(file);
      setCurrentPage("results");
    } catch (error) {
      console.error("Error:", error);
      toast.error(
        error instanceof TypeError
          ? "Could not reach the server. It may be waking up - please try again in a moment."
          : error.message || "Failed to analyze resume. Please try again."
      );
    } finally {
      setIsLoading(false);
    }
  };

  const handleAnalyzeNew = (file) => {
    handleUpload(file);
  };

  const handleMatchJD = async (jobDescription) => {
    if (!resumeFile) {
      throw new Error("No resume available to match. Please upload again.");
    }

    const formData = new FormData();
    formData.append("file", resumeFile);
    formData.append("job_description", jobDescription);

    const response = await fetch(`${API_URL}/match-jd`, {
      method: "POST",
      body: formData,
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || "Could not match against this job description");
    }

    return response.json();
  };

  const handleSemantic = (jobDescription) =>
    postJSON(
      "/semantic-match",
      { resume_text: analysisData.resume_text, job_description: jobDescription },
      "Could not compare the resume with this job description"
    );

  const handleCoach = (jobDescription, question) =>
    postJSON(
      "/coach",
      { resume_text: analysisData.resume_text, job_description: jobDescription, question },
      "The coach could not answer right now"
    );

  const handleRewrite = (bullet) =>
    postJSON("/rewrite-bullet", { bullet }, "Could not rewrite this bullet");

  return (
    <div className="app">
      <Toaster position="top-center" />
      {currentPage === "upload" && (
        <UploadPage onUpload={handleUpload} isLoading={isLoading} />
      )}

      {currentPage === "results" && analysisData && (
        <ResultsPage
          key={analysisData.filename}
          data={analysisData}
          onAnalyzeNew={handleAnalyzeNew}
          isLoading={isLoading}
          onMatchJD={handleMatchJD}
          onSemantic={handleSemantic}
          onCoach={handleCoach}
          onRewrite={handleRewrite}
        />
      )}
    </div>
  );
}

export default App;
