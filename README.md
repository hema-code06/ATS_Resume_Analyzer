# 📄 ATS Resume Analyzer

**🌐 Live application:** [ats-resume-analyzer](https://ats-resume-analyzer-neon.vercel.app/) 

**Upload a resume and get an instant ATS score, your top 3 matching job roles out of 40, and a clear breakdown of the skills you have and the ones you are missing. Paste a real job description to see how well your resume fits that exact posting.**

* **ATS score and role matching:** a 0–100 score, the top 3 roles from 40 built-in roles in 19 categories, and a per-role skill gap report.
* **Job description match:** a custom match score against any pasted posting, with AI-backed (or rule-based) suggestions on what to learn next.
* **Formatting check:** flags structural issues that trip up ATS parsers, such as images, tables, page count and low skill keyword density.
* **Private by design:** no sign-up and no resume storage. Files are processed per request and discarded once the response is sent.

## ✨ Features

### 📤 Resume upload

- Upload a `.pdf`, `.docx`, `.jpg`, `.jpeg` or `.png` resume by drag and drop or by browsing.
- Image resumes are read with OCR (Tesseract).
- Unsupported file types are rejected with a clear message, both in the browser and on the server.
- Upload a new resume at any time from the results page.

### 📊 ATS score

- A 0–100 score from a 3-tier weighted skill system (High, Medium and Low value skills).
- A score level of Excellent (85+), Good (70+), Fair (55+) or Poor, shown with a color-coded score bar and an animated counter.

### 🎯 Role matching

- Top 3 role matches, ranked across 40 roles in 19 categories.
- Required skills and preferred skills are scored independently, and shown as two separate percentages per role instead of one blended number, since they answer different questions.
- **Skill gap report** per role: the skills you already have, the required skills you are missing and the preferred skills you are missing. Long skill lists collapse behind a "+N more" button.

### 📝 Match against a job description

- Paste any real job posting and get a custom match score against that exact listing.
- See which of the posting's skills you have and which are missing.
- Get up to 5 prioritized suggestions on which missing skills to learn first, written by an LLM (Groq) when configured, or by a rule-based fallback. The source is always labeled in the response.
- The last 5 checks of the session are kept as quick-access chips, so you can reopen an earlier result without calling the API again.

### 📋✅ ATS formatting check

- Page count and word count.
- Embedded images and tables, both of which can make ATS parsers drop or scramble content.
- A stronger, separate warning when the entire resume was submitted as an image file.
- **Skill density:** the percentage of the resume's words that are recognized skill keywords, labeled Strong, Moderate or Low.
- Email address and phone number detection.
- An overall "ATS Friendly" or "Needs Attention" badge with the list of warnings.

### 🔒 Privacy

- No accounts, no database, and no resume storage anywhere in the application.
- Uploaded files are processed per request and discarded once the response is sent.

## 📊 How the ATS score works

Every detected skill is worth points based on its tier. Low-value skills (generic soft skills such as "Communication" or "Time Management") are filtered out entirely before scoring and do not count toward or against the score.

| Tier | Points per skill | Examples |
| --- | --- | --- |
| High | 6 | React, Python, AWS, Diagnosis, Contract Drafting |
| Medium | 3 | Redux, Git, CSS, Medical Documentation, CRM Software |
| Low | Filtered out, not scored | Communication, Time Management, Adaptability |

The final score is the total points earned, normalized against the maximum possible points for the number of skills detected, and capped at 100. Detected skills that are not listed in any tier are counted as 2 points.

| Score | Level |
| --- | --- |
| 85 and above | Excellent |
| 70 to 84 | Good |
| 55 to 69 | Fair |
| Below 55 | Poor |

## 🎯 Role matching

Role matching runs against the *full* set of detected skills, including soft skills, because some roles (Product Manager, Sales Manager) genuinely list skills like "Communication" as required, and it would be wrong to strip them out just because they do not count toward the separate ATS score.

- **Weighted skills:** inside role matching, skills are weighted by tier (High 3, Medium 2, Low 1).
- **Partial credit:** a missing skill earns half credit when you already have a closely related skill from the same skill cluster (for example, you know React and the role asks for Vue.js). It is still listed as missing, so you know what to learn.
- **Fairness curve:** raw match rates pass through a gentle curve (exponent 0.75) so that a partial match is not punished too harshly.
- **Ranking:** roles are ranked by 60% required-skill match and 40% preferred-skill match.

All weights, thresholds and role data live in `backend/skills_data.json`, so roles and skills can be extended without changing code.

## 💼 Match against a job description

Beyond the 40 built-in roles, you can paste any real job posting and get a custom analysis using the exact same detection and weighting engine:

- Skills are extracted from the pasted job description using the same regex-based engine used for resumes.
- The resume is scored against *that specific listing's* skill set, not a generic template, using the same tier weights, partial credit and fairness curve.
- Suggestions on what to learn next come from a live LLM call (Groq) when configured, with an automatic fallback to rule-based suggestions generated from the same skill-tier and skill-cluster data that powers the main matching engine. The source is always labeled honestly in the response.

## 📋✅ ATS formatting check

Separate from skill scoring, this checks structural traits that commonly break real ATS parsers:

- Page count and word count
- Whether the file contains embedded images or tables, and a distinct, stronger warning if the entire resume was submitted as an image file
- **Skill density:** 6% or more is Strong, 3% to 6% is Moderate, below 3% is Low
- Whether an email address and a phone number are detected
- Very little extractable text, and resumes longer than 2 pages

## 🛠️ Tech stack

### Frontend

| Technology | Purpose |
| --- | --- |
| React 19 and Vite | UI framework and build tool |
| React Hot Toast | Toast notifications for errors and validation feedback |
| CSS | Component styling |

Animations (score counter, progress bars, card transitions, tooltips) are hand-built with React state and CSS transitions rather than an animation library, and icons are inline SVGs, so there is no icon or charting library dependency.

### Backend

| Technology | Purpose |
| --- | --- |
| Python and FastAPI | REST API framework |
| Uvicorn | ASGI server |
| pdfplumber | PDF text extraction and structural analysis |
| python-docx | DOCX text extraction and structural analysis |
| pytesseract and Pillow | OCR text extraction for image-based resumes |
| Groq | LLM-generated skill-gap suggestions for the job description match |
| Regex (`re`) | Custom skill detection engine with a skill-variation map |
| python-multipart | File upload handling |

### Hosting and tooling

| Service | Purpose |
| --- | --- |
| Render | Backend API |
| ESLint | Frontend linting |

## 🧭 Architecture

```text
React + Vite client
      |  POST /upload, POST /match-jd  (VITE_API_URL)
      v
FastAPI backend
      |-- resume_parser.py       text extraction (PDF, DOCX, OCR) and formatting check
      |-- ai_analyzer.py         skill detection, ATS score, role matching, JD matching
      |-- ai_suggestions.py      Groq LLM suggestions with rule-based fallback
      '-- skills_data.json       roles, skill tiers, variations, clusters, weights
```

1. The user uploads a resume. The client checks the file type and sends it to `POST /upload`.
2. The backend extracts the text (pdfplumber for PDF, python-docx for DOCX, Tesseract OCR for images) and normalizes it.
3. The detection engine finds skills using a skill-variation map, so different spellings of the same skill resolve to one skill.
4. The backend calculates the ATS score, the top 3 roles and the formatting check, and returns everything in one response.
5. For a job description match, the client re-sends the same resume with the pasted text to `POST /match-jd`. The backend never keeps the file between requests.
6. The suggestion step tries the Groq LLM first and falls back to rule-based suggestions if there is no API key or the call fails.
7. On load, the client sends a request to the backend so a sleeping server starts waking up before the first upload.

## 🔧 Local setup

Requirements: Python 3.10 or newer, Node.js 20.19 or newer (required by Vite 8), and the [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) program installed on your machine (needed only for JPG and PNG resumes).

### 1. Backend

```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --reload
# Runs at http://localhost:8000
```

Optional: set a Groq API key to turn on LLM suggestions for the job description match. Without it, rule-based suggestions are used.

```bash
# macOS / Linux
export GROQ_API_KEY=your_groq_api_key

# Windows (PowerShell)
$env:GROQ_API_KEY="your_groq_api_key"
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
# Runs at http://localhost:5173
```

The frontend reads the backend URL from `VITE_API_URL`. Create a `.env.local` file in `frontend/` for local development:

```env
VITE_API_URL=http://localhost:8000
```

## 🚀 Deployment

### Backend on Render

- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Add `GROQ_API_KEY` as an environment variable if you want LLM suggestions (optional)
- Image resumes need the Tesseract program on the server. If it is not installed, JPG and PNG uploads fail while PDF and DOCX keep working.
- The Render service can take up to a minute to wake up after a period of inactivity, so the first request after a pause may be slow.

### Frontend

- Build command: `npm run build`, output folder: `dist`
- Set `VITE_API_URL` to your deployed backend URL in the hosting platform's environment variable settings. 

## 🛡️ Security and privacy

- Resumes are never saved to a database or kept between requests
- The server accepts only PDF, DOCX, JPG and PNG files, and the client checks the type before uploading
- The Groq API key is read from an environment variable and is never stored in the code
- Job description text sent to the LLM is limited to its first 1,500 characters
- The LLM is told to suggest only skills from the detected missing list, and its answer is validated as a list before use
- Environment files and virtual environments are excluded from Git

## ⏳ Known limitations

- Skill detection is keyword-based, so a skill that is not in the skills data is not detected.
- DOCX text is read from paragraphs, so text that sits only inside tables is not read for skill detection.
- There is no file size limit on uploads.
- The backend allows requests from any origin.
- Page count is not available for DOCX files.

## 📈 Future improvements

- [ ] Downloadable PDF export of the full analysis
- [ ] Continued expansion of role and skill coverage across more domains
- [ ] Multi-language resume support
- [ ] Resume formatting suggestions beyond keyword scoring (for example bullet structure and action verbs)
- [ ] Support for comparing multiple resumes against the same job description

---

*Built with ❤️ React · Vite · FastAPI · Python · Tesseract OCR · Groq*
