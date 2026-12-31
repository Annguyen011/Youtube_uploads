# KINO STUDIO — YouTube Uploader & AI Title Studio

<p align="left">
  🌐 <strong>Language / Ngôn ngữ:</strong> <a href="README.md">🇻🇳 Tiếng Việt</a> · <strong>🇬🇧 English</strong>
</p>

<p align="left">
  <a href="https://github.com/Annguyen011/Youtube_uploads/stargazers"><img src="https://img.shields.io/github/stars/Annguyen011/Youtube_uploads?style=flat-square&logo=github&label=Stars&color=F59E0B" alt="GitHub Stars"></a>
  <a href="https://github.com/Annguyen011/Youtube_uploads/network/members"><img src="https://img.shields.io/github/forks/Annguyen011/Youtube_uploads?style=flat-square&logo=github&label=Forks&color=3B82F6" alt="GitHub Forks"></a>
  <a href="https://github.com/Annguyen011/Youtube_uploads/commits/main"><img src="https://img.shields.io/github/last-commit/Annguyen011/Youtube_uploads?style=flat-square&label=Updated&color=16A34A" alt="Last Commit"></a>
  <a href="https://github.com/Annguyen011/Youtube_uploads/issues"><img src="https://img.shields.io/github/issues/Annguyen011/Youtube_uploads?style=flat-square&label=Issues&color=E5484D" alt="GitHub Issues"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/AI-Gemini%20%7C%20Groq%20%7C%20OpenRouter-8B5CF6?style=flat-square" alt="Free AI APIs">
</p>

<p align="left">
  <a href="https://kino-studio-youtube-uploader.onrender.com"><img src="https://img.shields.io/badge/🌐_Open_Live_Web_App-kino--studio.onrender.com-D92D20?style=for-the-badge" alt="Open Live Web App"></a>
  <a href="http://localhost:5000"><img src="https://img.shields.io/badge/▶_Run_Locally-localhost:5000-18181B?style=for-the-badge" alt="Run Locally"></a>
  <a href="https://render.com/deploy?repo=https://github.com/Annguyen011/Youtube_uploads"><img src="https://img.shields.io/badge/☁_Deploy_Your_Own-Render_Free-16A34A?style=for-the-badge" alt="Deploy to Render"></a>
</p>

> **Try it instantly in your browser (no installation needed)**: 👉 **[https://kino-studio-youtube-uploader.onrender.com](https://kino-studio-youtube-uploader.onrender.com)**
> *(Render's free tier sleeps after 15 minutes of inactivity and wakes up in ~20–30 seconds. For **zero-copy Local Folder Mode & deleting original video files after upload**, run locally with `./start.sh`.)*

![KINO STUDIO — Light (Warm Paper) & Dark (Dimmed Slate) UI](docs/images/kino-studio-banner.jpg)

**KINO STUDIO** is a creator-grade web application for **batch uploading YouTube Shorts & Long videos**, auto-filtering Shorts, generating **high-CTR multilingual titles with free AI APIs (listening to audio + viewing keyframes)**, uploading or auto-generating `1280×720` thumbnails, scheduling via an interactive **Weekly Publishing Plan & 7×24 Audience Heatmap**, managing/deleting all channel videos, and switching between multiple YouTube channels in **1 click**.

---

## Table of Contents

1. [4-Step Automated Workflow](#1-4-step-automated-workflow)
2. [AI Title Engine & Auto-Thumbnail Generator](#2-ai-title-engine--auto-thumbnail-generator)
3. [Weekly Publishing Plan & 7×24 Audience Heatmap](#3-weekly-publishing-plan--724-audience-heatmap)
4. [Quick Start (Under 2 Minutes)](#4-quick-start-under-2-minutes)
5. [One-Time YouTube & Free AI Setup](#5-one-time-youtube--free-ai-setup)
6. [Basic vs. Advanced Upload Modes](#6-basic-vs-advanced-upload-modes)
7. [Project Structure & Tests](#7-project-structure--tests)

---

## 1. 4-Step Automated Workflow

![KINO STUDIO — 4-Step Automated Workflow](docs/images/kino-studio-workflow.jpg)

- **01 / Pick Videos & Filter Shorts**: Drag-and-drop files or use **Local Folder Mode** (zero-copy 10× faster, live first-scene preview thumbnails, automatic `9:16` Shorts vs. `16:9` Long detection, 1-click *Keep Shorts Only* & *Skip Already-Uploaded*).
- **02 / Multithreaded AI Titles & Thumbnails**: Generates titles in parallel across multiple threads, automatically skips videos with manual titles, and optionally imports existing `titles.txt`, `manifest_finish.json`, and `*_thumb.png` files from your folder.
- **03 / Parallel Resumable Upload & Scheduling**: Multi-threaded `16 MB/chunk` resumable uploads with exponential backoff retry, real-time **Server-Sent Events (SSE)** progress bar with animated horizontal rocket + exhaust smoke trail.
- **04 / Auto Cleanup & Multi-Account Switcher**: Deletes uploaded files automatically with a dedicated cleanup progress phase; remembers multiple YouTube channels for instant 1-click switching right from the top header.

---

## 2. AI Title Engine & Auto-Thumbnail Generator

![KINO STUDIO — AI Title Audio+Vision & Auto Thumbnail Engine](docs/images/kino-studio-ai-thumb.jpg)

- **Audio + 5 Keyframes Grounding (Google Gemini)**: Extracts compressed mono audio (~150 KB) + 5 frames in memory so Gemini actually *listens* to the narration and *sees* the visuals — generating accurate, sharp, scroll-stopping titles.
- **Built-in Title Styles right on the Upload page**:
  - `🤖 Auto` (auto-detects video genre)
  - `🏕️ 100 Days Survival Challenge` (high-stakes survival & 100-day format)
  - `🧠 Psychology & Health`, `💡 Life Hacks & Facts`, `🎭 Storytelling & Drama`, `📈 Finance & Tech`, or `⚙️ Custom Prompt`.
- **17 Languages + Live CTR Score (0–100)**: Native cultural transcreation (not literal translation), per-video **`✨ 5 Angles`** picker, and discoverability keyword/hashtag chips.
- **3 Thumbnail Modes**: YouTube default • **Upload custom thumbnails** (shared or per-video) • **Auto-generate `1280×720` thumbnails** from the sharpest video frame + customizable top badge (`100 DAYS`, `SURVIVAL`…) + bold outlined headline with live preview.

---

## 3. Weekly Publishing Plan & 7×24 Audience Heatmap

![KINO STUDIO — Weekly Publishing Plan & 7x24 Audience Activity Heatmap](docs/images/kino-studio-schedule.jpg)

- **Weekly Publishing Plan (Separate Shorts & Long slots)**:
  - Preloaded with a balanced **4 videos/week** preset (**Mon** `19:00` Shorts • **Wed** `19:30` Shorts • **Fri** `19:00` Shorts • **Sun** `10:00` Long) with live monthly totals (`4 Long • 12 Shorts • 16 Total`).
  - Click any day card to cycle `Shorts → Long → Off` and edit exact times; start from **This week**, **Next week**, **+2/+3 weeks**, **Custom date**, **After a posted video**, or **After a scheduled video**.
- **Interactive 7×24 Audience Activity Heatmap**:
  - Displays viewer activity across 7 days × 24 hours (blending your channel's real video performance with peak-time baselines).
  - Click **✨ Auto-schedule to peak hours** or pick a video and **click any hour cell directly on the heatmap** to schedule it instantly.

---

## 4. Quick Start (Under 2 Minutes)

### Prerequisites
- **Python 3.10+**
- **FFmpeg & FFprobe**:
  - Ubuntu / Debian: `sudo apt update && sudo apt install -y python3-venv ffmpeg`
  - Fedora: `sudo dnf install -y python3 ffmpeg`
  - Arch Linux: `sudo pacman -S python ffmpeg`
  - macOS: `brew install python ffmpeg`
  - Windows: Install [Python](https://www.python.org/downloads/) *(check Add Python to PATH)* and [FFmpeg](https://www.gyan.dev/ffmpeg/builds/).

### Linux / macOS
```bash
git clone https://github.com/Annguyen011/Youtube_uploads.git
cd Youtube_uploads
chmod +x start.sh run.sh
./start.sh
```
> `./start.sh` creates `.venv`, installs dependencies (`Flask`, `Waitress`, `Pillow`, Google APIs), launches the **16-thread Waitress WSGI server**, and opens **`http://localhost:5000`**.
> Use `./run.sh` if you prefer running in the foreground with live terminal logs.

### Windows (PowerShell)
```powershell
git clone https://github.com/Annguyen011/Youtube_uploads.git
cd Youtube_uploads\youtube_uploader
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```
Then open **`http://localhost:5000`**.

---

## 5. One-Time YouTube & Free AI Setup

### Step A — Connect YouTube (One-Time App Setup)
1. Open [Google Cloud Console](https://console.cloud.google.com/) → Create a Project → Enable **YouTube Data API v3**.
2. Go to **APIs & Services → OAuth consent screen** → Choose **External** → Add your Gmail address under **Test users**.
3. Go to **Credentials → Create Credentials → OAuth client ID** → Choose **Desktop app** (or Web application with Redirect URI `http://localhost:5000/oauth2callback`, plus `https://<your-app>.onrender.com/oauth2callback` if deployed online) → Download `client_secrets.json`.
4. Visit **`/setup`** → Upload (or paste) `client_secrets.json` → Click **Save**.
5. From then on, adding any YouTube channel is literally **1 click** (`Sign in with Google`), and all remembered channels can be switched from the top header.

### Step B — Add a Free AI API Key (Google Gemini Recommended)
Open **TITLE STUDIO & SETTINGS (`/setup#ai-hub`)**, pick a free provider, paste your key, and click **🔌 Test API Key**:

| Provider | Free Tier | Audio + Video Vision | Get API Key |
|---|:---:|:---:|---|
| **Google Gemini** *(Recommended)* | Yes | **Yes (Audio + 5 frames)** | [aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey) |
| **Groq** *(Ultra-fast)* | Yes | No | [console.groq.com/keys](https://console.groq.com/keys) |
| **OpenRouter** *(Many `:free` models)* | Yes | No | [openrouter.ai/keys](https://openrouter.ai/keys) |
| **GitHub Models** *(GPT-4o Mini)* | Yes | No | [github.com/settings/tokens](https://github.com/settings/tokens) |

---

## 6. Basic vs. Advanced Upload Modes

Use the **⚡ Basic / 🎛️ Advanced** switcher at the top right of **UPLOADER (`/upload`)**:
- **⚡ Basic (Beginner-friendly)**: Clean 3-step flow — Pick videos → Generate titles → Upload or Schedule.
- **🎛️ Advanced (Full Studio Suite)**: Unlocks the Weekly Publishing Plan, 7×24 Audience Heatmap, Custom/Auto Thumbnails, AI Styles (100 Days Survival, Auto…), Multilingual Pills, Discoverability Tags, opt-in `titles.txt` / `manifest_finish.json` / `*_thumb.png` loader, and the **`Ctrl+K` / `⌘K`** Command Palette.

---

## 7. Project Structure & Tests

```text
.
├── start.sh                 # Background launcher & browser opener (Linux)
├── run.sh                   # Foreground terminal runner
├── Dockerfile               # Docker image (Python 3.12 + FFmpeg + fonts-dejavu)
├── render.yaml              # 1-click free Render Blueprint config
├── docs/images/             # Studio showcase & workflow illustrations
└── youtube_uploader/
    ├── app.py               # Flask + Waitress WSGI (16 threads), SSE, Gzip & APIs
    ├── yt_upload.py         # Multi-account OAuth, 16MB/chunk upload, thumbnails & video manager
    ├── ai_engine.py         # Multilingual AI, Audio+Vision Gemini, 100-Day style & CTR scoring
    ├── media_probe.py       # Short/Long probing, parallel frame/audio extraction & Auto-Thumbnail
    ├── upload_manager.py    # Background upload queue & real/temp file cleanup tracking
    ├── scheduler.py         # Local background upload scheduler
    ├── templates/           # KINO STUDIO templates (Warm Paper & Dimmed Dark)
    ├── static/style.css     # Editorial Broadcast Studio + Lucian micro-UI suite
    └── tests/               # 38 unit tests (unittest)
```

### Run Tests
```bash
cd youtube_uploader
.venv/bin/python -m unittest discover -s tests -q
```

### Security
All local secrets and media (`youtube_uploader/config/*.json`, `youtube_uploader/config/tokens/`, `youtube_uploader/jobs/*.json`, `youtube_uploader/uploads/`) are excluded via `.gitignore` and are **never** pushed to GitHub.
