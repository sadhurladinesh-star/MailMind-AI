
import os
import json
import sqlite3
import hashlib
import base64
import re

from pathlib import Path
from typing import Optional
from datetime import datetime
from email.message import EmailMessage
from email.utils import parseaddr

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from dotenv import load_dotenv

# --------------------------------------------------
# PATHS AND CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent

load_dotenv(PROJECT_DIR / ".env")

TOKEN_FILE = BASE_DIR / "token.json"
CLIENT_SECRET_FILE = BASE_DIR / "client_secret.json"

# Separate task database so we don't overwrite other project databases.
DB_FILE = BASE_DIR / "mailmind_tasks.db"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send"
]

app = FastAPI(title="MailMind AI", version="0.2.0")


# --------------------------------------------------
# DATABASE
# --------------------------------------------------

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                deadline TEXT DEFAULT '',
                priority TEXT DEFAULT 'Medium',
                source_email_id TEXT DEFAULT '',
                fingerprint TEXT UNIQUE,
                status TEXT DEFAULT 'Pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


init_db()


# --------------------------------------------------
# GMAIL SERVICE
# --------------------------------------------------

def gmail_service():
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from google.auth.transport.requests import Request as GoogleRequest
    except ImportError as exc:
        raise HTTPException(
            500, "Gmail packages are missing. Run run_windows.bat again."
        ) from exc

    if not TOKEN_FILE.exists():
        raise HTTPException(
            401, "Gmail is not connected. Click Connect Gmail first."
        )

    creds = Credentials.from_authorized_user_file(
        str(TOKEN_FILE), SCOPES
    )

    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(GoogleRequest())
            TOKEN_FILE.write_text(
                creds.to_json(), encoding="utf-8"
            )
        except Exception as exc:
            raise HTTPException(
                401, "Gmail authorization expired. Reconnect Gmail."
            ) from exc

    if not creds.valid:
        raise HTTPException(
            401, "Gmail is not connected. Reconnect Gmail."
        )

    granted = set(creds.scopes or [])
    if not set(SCOPES).issubset(granted):
        raise HTTPException(
            401,
            "Gmail permissions need updating. Disconnect and reconnect Gmail."
        )

    return build(
        "gmail", "v1",
        credentials=creds,
        cache_discovery=False
    )


# --------------------------------------------------
# REQUEST MODELS
# --------------------------------------------------

class AnalyzeRequest(BaseModel):
    subject: str = ""
    sender: str = ""
    body: str = ""
    email_id: str = ""


class TaskRequest(BaseModel):
    title: str
    deadline: str = ""
    priority: str = "Medium"
    source_email_id: str = ""


class TaskStatusRequest(BaseModel):
    status: str


class GmailSendRequest(BaseModel):
    to: str
    subject: str = ""
    body: str
    email_id: str


# --------------------------------------------------
# STATUS
# --------------------------------------------------

@app.get("/api/status")
def status():
    return {
        "app": "MailMind AI",
        "gmail_connected": TOKEN_FILE.exists(),
        "gmail_scope": "read-only and send"
    }


# --------------------------------------------------
# GMAIL CONNECTION
# --------------------------------------------------

@app.get("/api/gmail/connect")
def gmail_connect():
    if not CLIENT_SECRET_FILE.exists():
        raise HTTPException(
            400,
            "Add your Google OAuth client_secret.json to the backend folder."
        )

    try:
        from google_auth_oauthlib.flow import Flow

        flow = Flow.from_client_secrets_file(
            str(CLIENT_SECRET_FILE),
            scopes=SCOPES
        )

        flow.redirect_uri = (
            "http://localhost:8000/api/gmail/callback"
        )

        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            code_challenge_method="S256"
        )

        oauth_data = {
            "state": state,
            "code_verifier": flow.code_verifier
        }

        (BASE_DIR / "oauth_state.txt").write_text(
            json.dumps(oauth_data),
            encoding="utf-8"
        )

        return RedirectResponse(authorization_url)

    except Exception as exc:
        raise HTTPException(
            500, f"Could not start Gmail connection: {exc}"
        ) from exc


@app.get("/api/gmail/callback")
def gmail_callback(
    request: Request,
    state: Optional[str] = None,
    code: Optional[str] = None,
    error: Optional[str] = None
):
    if error:
        return RedirectResponse("/?gmail_error=" + error)

    if not code or not state:
        raise HTTPException(
            400, "Google did not return an authorization code."
        )

    state_file = BASE_DIR / "oauth_state.txt"

    if not state_file.exists():
        raise HTTPException(
            400, "OAuth session expired. Connect Gmail again."
        )

    try:
        oauth_data = json.loads(
            state_file.read_text(encoding="utf-8")
        )

        if oauth_data.get("state") != state:
            raise HTTPException(
                400, "OAuth state did not match. Connect Gmail again."
            )

        from google_auth_oauthlib.flow import Flow

        flow = Flow.from_client_secrets_file(
            str(CLIENT_SECRET_FILE),
            scopes=SCOPES,
            state=state,
            code_verifier=oauth_data.get("code_verifier"),
            autogenerate_code_verifier=False
        )

        flow.redirect_uri = (
            "http://localhost:8000/api/gmail/callback"
        )

        flow.fetch_token(code=code)

        TOKEN_FILE.write_text(
            flow.credentials.to_json(),
            encoding="utf-8"
        )

        state_file.unlink(missing_ok=True)

        return RedirectResponse("/?gmail_connected=1")

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            400, f"Gmail authorization failed: {exc}"
        ) from exc


# --------------------------------------------------
# GMAIL INBOX
# --------------------------------------------------

@app.get("/api/gmail/messages")
def gmail_messages(max_results: int = 15):
    max_results = max(1, min(max_results, 50))

    service = gmail_service()

    result = service.users().messages().list(
        userId="me",
        maxResults=max_results
    ).execute()

    messages = []

    for item in result.get("messages", []):
        msg = service.users().messages().get(
            userId="me",
            id=item["id"],
            format="metadata",
            metadataHeaders=["From", "Subject", "Date"]
        ).execute()

        headers = {
            h["name"].lower(): h["value"]
            for h in msg.get("payload", {}).get("headers", [])
        }

        messages.append({
            "id": msg["id"],
            "thread_id": msg.get("threadId"),
            "from": headers.get("from", "Unknown sender"),
            "subject": headers.get("subject", "(No subject)"),
            "date": headers.get("date", ""),
            "snippet": msg.get("snippet", "")
        })

    return {
        "messages": messages,
        "count": len(messages)
    }


@app.post("/api/gmail/disconnect")
def gmail_disconnect():
    TOKEN_FILE.unlink(missing_ok=True)
    return {"ok": True}


# --------------------------------------------------
# GMAIL SEND REPLY
# --------------------------------------------------

@app.post("/api/gmail/send")
def gmail_send(data: GmailSendRequest):
    service = gmail_service()

    recipient = parseaddr(data.to)[1]

    if not recipient or "@" not in recipient:
        raise HTTPException(400, "Invalid recipient email address.")

    if not data.email_id:
        raise HTTPException(400, "Original email ID is required.")

    try:
        original = service.users().messages().get(
            userId="me",
            id=data.email_id,
            format="metadata",
            metadataHeaders=["From", "Subject"]
        ).execute()

        headers = {
            h["name"].lower(): h["value"]
            for h in original.get("payload", {}).get("headers", [])
        }

        original_sender = parseaddr(
            headers.get("from", "")
        )[1]

        if recipient.lower() != original_sender.lower():
            raise HTTPException(
                400,
                "Reply recipient must match the original email sender."
            )

        message = EmailMessage()
        message["To"] = recipient
        message["Subject"] = (
            data.subject
            if data.subject.lower().startswith("re:")
            else "Re: " + data.subject
        )

        message.set_content(data.body)

        encoded = base64.urlsafe_b64encode(
            message.as_bytes()
        ).decode()

        sent = service.users().messages().send(
            userId="me",
            body={
                "raw": encoded,
                "threadId": original.get("threadId")
            }
        ).execute()

        return {
            "success": True,
            "message": "Reply sent successfully.",
            "message_id": sent.get("id")
        }

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            502, f"Could not send Gmail reply: {exc}"
        ) from exc


# --------------------------------------------------
# AI EMAIL ANALYSIS
# --------------------------------------------------

def extract_json(text):
    text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)

    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    return None


@app.post("/api/ai/analyze")
def analyze_email(data: AnalyzeRequest):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()

    if not api_key:
        raise HTTPException(
            400,
            "Add GEMINI_API_KEY to the project .env file."
        )

    try:
        import requests

        model = os.getenv(
            "GEMINI_MODEL", "gemini-2.5-flash"
        )

        prompt = f"""
Analyze this email for the user.

Return ONLY valid JSON. Do not include markdown code fences.

Use this exact structure:

{{
  "summary": "Short email summary",
  "action_items": [
    {{
      "task": "Action that the user must perform",
      "deadline": "Explicit deadline or empty string",
      "priority": "Low, Medium, or High"
    }}
  ],
  "deadlines": "Explicit deadlines only",
  "overall_priority": "Low, Medium, or High",
  "priority_reason": "Short explanation",
  "suggested_reply": "A professional reply the user can edit"
}}

Rules:
- Never invent action items.
- Only use deadlines explicitly stated in the email.
- If no action is required, return an empty action_items array.
- Keep the suggested reply polite and relevant.
- Do not send the email.
- Do not invent facts.

EMAIL DETAILS:

From: {data.sender}
Subject: {data.subject}
Email: {data.body}
"""

        url = (
            "https://generativelanguage.googleapis.com/"
            f"v1beta/models/{model}:generateContent?key={api_key}"
        )

        response = requests.post(
            url,
            json={
                "contents": [
                    {"parts": [{"text": prompt}]}
                ],
                "generationConfig": {
                    "responseMimeType": "application/json"
                }
            },
            timeout=45
        )

        response.raise_for_status()

        payload = response.json()

        ai_text = (
            payload["candidates"][0]["content"]["parts"][0]["text"]
        )

        result = extract_json(ai_text)

        if not isinstance(result, dict):
            raise ValueError("Gemini did not return valid JSON.")

        summary = result.get("summary", "")
        action_items = result.get("action_items", [])
        deadlines = result.get("deadlines", "")
        priority = result.get("overall_priority", "Medium")
        reason = result.get("priority_reason", "")
        suggested_reply = result.get("suggested_reply", "")

        if not isinstance(action_items, list):
            action_items = []

        if not isinstance(suggested_reply, str):
            suggested_reply = ""

        analysis = (
            f"Priority: {priority}\n\n"
            f"Summary: {summary}\n\n"
            f"Action items: {json.dumps(action_items, ensure_ascii=False)}\n\n"
            f"Deadlines: {deadlines}\n\n"
            f"Priority reason: {reason}\n\n"
            f"Suggested reply: {suggested_reply}"
        )

        return {
            "analysis": analysis,
            "summary": summary,
            "action_items": action_items,
            "deadlines": deadlines,
            "overall_priority": priority,
            "priority_reason": reason,
            "suggested_reply": suggested_reply,
            "email_id": data.email_id
        }

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            502, f"AI analysis failed: {exc}"
        ) from exc


# --------------------------------------------------
# TASK CREATION AND DUPLICATE DETECTION
# --------------------------------------------------

@app.get("/api/tasks")
def get_tasks():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY id DESC"
        ).fetchall()

    return {
        "tasks": [dict(row) for row in rows]
    }


@app.post("/api/tasks")
def create_task(data: TaskRequest):
    title = data.title.strip()

    if not title:
        raise HTTPException(400, "Task title cannot be empty.")

    fingerprint_source = (
        title.lower() + "|" + data.deadline.strip().lower()
    )

    fingerprint = hashlib.sha256(
        fingerprint_source.encode("utf-8")
    ).hexdigest()

    try:
        with get_db() as conn:
            existing = conn.execute(
                "SELECT id FROM tasks WHERE fingerprint = ?",
                (fingerprint,)
            ).fetchone()

            if existing:
                return {
                    "created": False,
                    "message": "Duplicate task already exists.",
                    "task_id": existing["id"]
                }

            cursor = conn.execute("""
                INSERT INTO tasks
                (title, deadline, priority, source_email_id,
                 fingerprint, status)
                VALUES (?, ?, ?, ?, ?, 'Pending')
            """, (
                title,
                data.deadline,
                data.priority,
                data.source_email_id,
                fingerprint
            ))

            task_id = cursor.lastrowid

        return {
            "created": True,
            "message": "Task created successfully.",
            "task_id": task_id
        }

    except sqlite3.Error as exc:
        raise HTTPException(
            500, f"Task database error: {exc}"
        ) from exc


# --------------------------------------------------
# TASK STATUS TRACKING
# --------------------------------------------------

@app.patch("/api/tasks/{task_id}")
def update_task_status(
    task_id: int,
    data: TaskStatusRequest
):
    allowed_statuses = [
        "Pending",
        "In Progress",
        "Completed"
    ]

    if data.status not in allowed_statuses:
        raise HTTPException(
            400,
            "Status must be Pending, In Progress, or Completed."
        )

    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE tasks SET status = ? WHERE id = ?",
            (data.status, task_id)
        )

        if cursor.rowcount == 0:
            raise HTTPException(404, "Task not found.")

    return {
        "success": True,
        "message": "Task status updated.",
        "status": data.status
    }


# --------------------------------------------------
# DASHBOARD COUNTS
# --------------------------------------------------

@app.get("/api/dashboard")
def dashboard():
    with get_db() as conn:
        row = conn.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'Pending'
                    THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN status = 'In Progress'
                    THEN 1 ELSE 0 END) AS in_progress,
                SUM(CASE WHEN status = 'Completed'
                    THEN 1 ELSE 0 END) AS completed
            FROM tasks
        """).fetchone()

    return {
        "total": row["total"] or 0,
        "pending": row["pending"] or 0,
        "in_progress": row["in_progress"] or 0,
        "completed": row["completed"] or 0
    }


# --------------------------------------------------
# SERVE FRONTEND
# --------------------------------------------------

app.mount(
    "/",
    StaticFiles(
        directory=PROJECT_DIR / "frontend",
        html=True
    ),
    name="frontend"
)
