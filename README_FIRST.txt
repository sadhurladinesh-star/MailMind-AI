MAILMIND AI - GMAIL STARTER (WINDOWS)

1. Extract this ZIP to a normal folder, e.g. Desktop\MailMind_AI_Gmail_Starter.
2. Open VS Code -> File -> Open Folder -> choose that folder.
3. In VS Code, click Terminal -> New Terminal.
4. Run: .\run_windows.bat
5. Wait for package installation and the server to start.
6. Open Chrome at http://127.0.0.1:8000

CONNECT REAL GMAIL
A. Open https://console.cloud.google.com/ and create a Google Cloud project.
B. In APIs & Services -> Library, enable Gmail API.
C. Configure Google Auth Platform / OAuth consent screen. For a personal Gmail account choose External, fill app details, and add your Gmail address as a Test user while the app is in Testing.
D. Create OAuth Client ID -> Web application.
E. Add this exact Authorized redirect URI:
   http://localhost:8000/api/gmail/callback
F. Download the OAuth client JSON file. Rename it client_secret.json.
G. Put it in this folder:
   MailMind_AI_Gmail_Starter\backend\client_secret.json
H. Restart the server and click Connect Gmail in MailMind.
I. Sign in with the Gmail account you added as a test user and allow the requested read-only Gmail permission.
J. Return to MailMind and click Refresh Inbox.

OPTIONAL GEMINI AI
1. Get an API key from https://aistudio.google.com/
2. Copy .env.example to a new file named .env in the project root.
3. Put your key after GEMINI_API_KEY= and save.
4. Restart the server. Select an email and click Analyse email.

IMPORTANT
- This is an early local development starter, not a finished production app or APK.
- Gmail is read-only. It cannot send, delete, or modify messages.
- No background sync is implemented. Messages are fetched only when you press Refresh.
- OAuth token is stored in backend\token.json. Keep it private and never share it.
- The current UI is a starter inbox/analysis screen. Secure MailMind user accounts, persistent task workflow, full message-body parsing, production token encryption, and Android Capacitor packaging are not yet included.
- For a public release, implement secure server-side sessions, CSRF protection, encrypted token storage, HTTPS, and Google OAuth verification as required.
