GEMINI_KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKE12345"
GROQ_KEY = "gsk_FAKEFAKEFAKEFAKEFAKEFAKE12345"


class FakeResponse:
    def __init__(self, status=200, payload=None, headers=None, bad_json=False):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload


def gemini_ok(text, prompt=11, completion=7):
    return FakeResponse(
        200,
        {
            "candidates": [{"content": {"parts": [{"text": text}]}}],
            "usageMetadata": {
                "promptTokenCount": prompt,
                "candidatesTokenCount": completion,
                "totalTokenCount": prompt + completion,
            },
        },
    )


def groq_ok(text, prompt=13, completion=5):
    return FakeResponse(
        200,
        {
            "choices": [{"message": {"content": text}}],
            "usage": {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
            },
        },
    )


class FakeNetwork:
    """Scripted replacement for requests.post. Responses are queued per provider
    ('gemini' = generateContent, 'embed' = embeddings, 'groq'); an Exception in the
    queue is raised instead of returned. Nothing ever touches the network."""

    def __init__(self):
        self.queues = {"gemini": [], "embed": [], "groq": []}
        self.calls = []

    def add(self, provider, *items):
        self.queues[provider].extend(items)

    def __call__(self, url, headers=None, json=None, timeout=None):
        if "groq" in url:
            kind = "groq"
        elif "embedcontents" in url.lower():
            kind = "embed"
        else:
            kind = "gemini"
        self.calls.append({"kind": kind, "url": url, "headers": headers, "json": json, "timeout": timeout})
        queue = self.queues[kind]
        if not queue:
            raise AssertionError(f"unexpected extra {kind} call")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def count(self, kind):
        return sum(1 for c in self.calls if c["kind"] == kind)


SAMPLE_RESUME = """Jane Doe
jane@example.com | +91 98765 00000

Skills
Python, FastAPI, React, PostgreSQL, Docker, AWS, Git

Experience
Backend Developer, Acme Corp
- Built REST APIs with FastAPI and PostgreSQL serving internal dashboards.
- Containerized services with Docker and deployed them on AWS EC2.
- Worked on a React admin console used by the support team.

Education
M.tech, Computer Science, XYZ University
"""

SAMPLE_JD = """We are hiring a Backend Engineer.
Requirements:
- Strong experience building REST APIs in Python
- Hands-on experience with Docker and Kubernetes
- Knowledge of SQL databases such as PostgreSQL
- Familiarity with AWS cloud services
"""
