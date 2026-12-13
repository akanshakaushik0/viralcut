# ViralCut AI — AI-Powered YouTube Shorts Generator

ViralCut AI is a full-stack OpusClip-style web application that converts long-form videos into multiple engaging **1080×1920 (9:16) vertical YouTube Shorts** with word-by-word animated captions, speaker/face-tracked framing, and AI-generated titles, descriptions, hashtags, and keywords.

## Key Features

- **Dashboard**: Tracks total videos processed, total clips generated, active jobs, average viral score, recent projects, and processing history.
- **Video Input**: Drag-and-drop upload (`MP4`, `MOV`, `M4V`, `WebM`, `MKV`, `AVI`) with progress tracking and magic-byte validation, plus authorized direct media URL import (official YouTube Data API v3 metadata check without bypassing DRM/ToS).
- **AI Pipeline**:
  - **FFmpeg** audio extraction (`16kHz` mono WAV) & high-quality `1080×1920` H.264/AAC export.
  - **OpenAI Whisper (`faster-whisper`)** free local speech-to-text with word-level timestamps in **English** and **Hindi**.
  - **Gemini AI (`gemini-2.5-flash`)** modular highlight detection (5–10 clips, 30–60s target, sentence-boundary aligned, non-clickbait titles/descriptions/hashtags/keywords).
  - **OpenCV Face Tracking** for intelligent 9:16 speaker framing with center-crop fallback.
- **Animated Captions & Video Editor**: Word-by-word animated ASS subtitles, live 9:16 preview player, clip trimming, framing selector, subtitle text editor, caption font/color/position controls, and one-click MP4 regeneration.
- **Downloads**: Individual MP4 downloads + full project ZIP bundle (MP4s + SRT subtitles + YouTube metadata JSON).

## Project Structure

```text
viralcut-ai/
├── .env.example
├── README.md
├── backend/
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py
│   │   ├── api/routes.py
│   │   ├── core/{config.py,exceptions.py,security.py}
│   │   ├── models/schemas.py
│   │   └── services/{ai_analyzer.py,face_tracking_service.py,ffmpeg_service.py,pipeline_service.py,storage_service.py,subtitle_service.py,transcription_service.py,url_import_service.py}
│   ├── storage/{uploads,audio,clips,subtitles,projects,temp}
│   └── tests/test_end_to_end.py
└── frontend/
    ├── package.json
    ├── vite.config.ts
    ├── index.html
    └── src/
        ├── App.tsx
        ├── api/client.ts
        ├── types/index.ts
        └── components/{DashboardView.tsx,UploadPanel.tsx,ProcessingView.tsx,ClipPreviewView.tsx,VideoEditorView.tsx,SettingsView.tsx}
```

## Setup & Configuration

### 1. Obtain a Free Gemini API Key
1. Visit Google AI Studio: `https://aistudio.google.com/apikey`
2. Click **Create API key** (free tier includes generous rate-limited requests at \$0 cost; paid billing only applies if you explicitly enable billing).
3. Copy `.env.example` to `backend/.env` and set `GEMINI_API_KEY`:

```powershell
Copy-Item .env.example backend/.env
```

### 2. Backend Setup (FastAPI)

```powershell
cd viralcut-ai/backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### 3. Frontend Setup (React + Tailwind)

```powershell
cd viralcut-ai/frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Running Tests

```powershell
cd viralcut-ai/backend
.venv\Scripts\pytest.exe -v tests/test_end_to_end.py
```
