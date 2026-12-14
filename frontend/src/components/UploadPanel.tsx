import React, { useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  FileVideo,
  Globe,
  Link2,
  Music,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { ProjectRecord } from '../types';

interface UploadPanelProps {
  maxUploadSizeMb: number;
  onProjectCreated: (project: ProjectRecord) => void;
}

const ALLOWED_EXTENSIONS = ['.mp4', '.mov', '.m4v', '.webm', '.mkv', '.avi'];

export const UploadPanel: React.FC<UploadPanelProps> = ({
  maxUploadSizeMb,
  onProjectCreated,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const audioInputRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedAudioFile, setSelectedAudioFile] = useState<File | null>(null);
  const [projectName, setProjectName] = useState('');
  const [language, setLanguage] = useState<'auto' | 'en' | 'hi'>('auto');
  const [targetClips, setTargetClips] = useState<number>(6);
  const [autoCopyrightSafe, setAutoCopyrightSafe] = useState<boolean>(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);

  const [videoUrl, setVideoUrl] = useState('');
  const [importingUrl, setImportingUrl] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const formatLimitLabel = (mb: number) =>
    mb >= 1024 ? `${(mb / 1024).toFixed(mb % 1024 === 0 ? 0 : 1)} GB (${mb} MB)` : `${mb} MB`;

  const formatFileSize = (bytes: number) => {
    const mb = bytes / (1024 * 1024);
    return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${mb.toFixed(2)} MB`;
  };

  const validateFile = (file: File): string | null => {
    const dotIdx = file.name.lastIndexOf('.');
    const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : '';
    if (!ALLOWED_EXTENSIONS.includes(ext)) {
      return `Unsupported file format "${ext || 'unknown'}". Allowed formats: ${ALLOWED_EXTENSIONS.join(', ')}.`;
    }
    const maxBytes = maxUploadSizeMb * 1024 * 1024;
    if (file.size > maxBytes) {
      return `File size (${formatFileSize(file.size)}) exceeds limit of ${formatLimitLabel(maxUploadSizeMb)}.`;
    }
    if (file.size < 1024) {
      return 'File is too small to be a valid video.';
    }
    return null;
  };

  const handleFilePick = (file: File | undefined) => {
    if (!file) return;
    setError(null);
    const err = validateFile(file);
    if (err) {
      setError(err);
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
    if (!projectName) {
      setProjectName(file.name.replace(/\.[^.]+$/, ''));
    }
  };

  const handleUploadSubmit = async () => {
    if (!selectedFile) {
      setError('Please select or drop a video file first.');
      return;
    }
    setError(null);
    setUploadProgress(0);
    try {
      const project = await api.uploadVideoWithProgress(
        selectedFile,
        {
          projectName: projectName.trim(),
          language,
          targetClips,
          autoCopyrightSafe,
          audioFile: selectedAudioFile,
        },
        (pct) => setUploadProgress(pct)
      );
      setSelectedFile(null);
      setSelectedAudioFile(null);
      setProjectName('');
      setUploadProgress(null);
      onProjectCreated(project);
    } catch (err) {
      setUploadProgress(null);
      setError(err instanceof Error ? err.message : 'Upload failed.');
    }
  };

  const handleUrlImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!videoUrl.trim()) {
      setError('Please enter an authorized video URL.');
      return;
    }
    setError(null);
    setImportingUrl(true);
    try {
      const project = await api.importVideoUrl({
        url: videoUrl.trim(),
        project_name: projectName.trim() || undefined,
        language,
        target_clips: targetClips,
        auto_copyright_safe: autoCopyrightSafe,
      });
      setVideoUrl('');
      setProjectName('');
      onProjectCreated(project);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'URL import failed.');
    } finally {
      setImportingUrl(false);
    }
  };

  return (
    <div className="rounded-2xl border border-white/10 bg-[#0e101b]/90 p-5 sm:p-6 shadow-2xl shadow-violet-950/10 backdrop-blur-xl">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold text-white">
            <Sparkles className="h-5 w-5 text-violet-400" />
            Create Viral Shorts Project
          </h2>
          <p className="mt-0.5 text-sm text-slate-400">
            Upload your video or import an authorized direct media URL to extract 5–10 AI-curated 9:16 Shorts.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-xs text-slate-300">
            <Globe className="h-3.5 w-3.5 text-blue-400" />
            <select
              aria-label="Caption and Speech Language"
              value={language}
              onChange={(e) => setLanguage(e.target.value as 'auto' | 'en' | 'hi')}
              className="bg-transparent text-xs font-medium text-slate-100 outline-none cursor-pointer"
            >
              <option value="auto" className="bg-[#0e101b]">Auto Detect (EN / HI)</option>
              <option value="en" className="bg-[#0e101b]">English</option>
              <option value="hi" className="bg-[#0e101b]">Hindi (हिन्दी)</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-xs text-slate-300">
            <span>Clips:</span>
            <select
              aria-label="Target clip count"
              value={targetClips}
              onChange={(e) => setTargetClips(Number(e.target.value))}
              className="bg-transparent text-xs font-medium text-slate-100 outline-none cursor-pointer"
            >
              {[5, 6, 7, 8, 9, 10].map((n) => (
                <option key={n} value={n} className="bg-[#0e101b]">
                  {n} Shorts
                </option>
              ))}
            </select>
          </div>

          <label
            title="Automatically add AI intro voiceover commentary + royalty-free background music on all generated clips"
            className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium cursor-pointer transition ${
              autoCopyrightSafe
                ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-200'
                : 'border-white/10 bg-white/5 text-slate-300 hover:text-white'
            }`}
          >
            <input
              type="checkbox"
              checked={autoCopyrightSafe}
              onChange={(e) => setAutoCopyrightSafe(e.target.checked)}
              className="sr-only"
            />
            <ShieldCheck className={`h-3.5 w-3.5 ${autoCopyrightSafe ? 'text-emerald-400' : 'text-slate-400'}`} />
            <span>Auto AI Voiceover + Free Music</span>
          </label>
        </div>
      </div>

      {error && (
        <div className="mb-4 flex items-start gap-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3.5 text-sm text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Upload Zone */}
        <div className="lg:col-span-7 flex flex-col justify-between">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              handleFilePick(e.dataTransfer.files?.[0]);
            }}
            onClick={() => fileInputRef.current?.click()}
            className={`group relative flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed p-6 text-center transition-all ${
              dragActive
                ? 'border-violet-400 bg-violet-500/10'
                : 'border-white/15 bg-white/[0.02] hover:border-violet-400/60 hover:bg-white/[0.04]'
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept={ALLOWED_EXTENSIONS.join(',')}
              className="hidden"
              onChange={(e) => handleFilePick(e.target.files?.[0])}
            />
            <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-gradient-to-br from-violet-500/20 to-blue-500/20 border border-violet-500/30 group-hover:scale-105 transition-transform">
              {selectedFile ? (
                <FileVideo className="h-6 w-6 text-violet-300" />
              ) : (
                <UploadCloud className="h-6 w-6 text-violet-300" />
              )}
            </div>

            {selectedFile ? (
              <div className="space-y-1">
                <p className="flex items-center justify-center gap-1.5 text-sm font-semibold text-white">
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                  {selectedFile.name}
                </p>
                <p className="text-xs text-slate-400">
                  {formatFileSize(selectedFile.size)} • Click to change file
                </p>
              </div>
            ) : (
              <div className="space-y-1">
                <p className="text-sm font-medium text-slate-200">
                  Drag & drop your video here, or{' '}
                  <span className="text-violet-400 underline underline-offset-2">browse</span>
                </p>
                <p className="text-xs text-slate-400">
                  MP4, MOV, WebM, MKV, AVI up to {formatLimitLabel(maxUploadSizeMb)}
                </p>
              </div>
            )}
          </div>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.02] px-3 py-2 text-xs">
            <input
              ref={audioInputRef}
              type="file"
              accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,.webm,.opus"
              className="hidden"
              onChange={(e) => setSelectedAudioFile(e.target.files?.[0] || null)}
            />
            <div className="flex items-center gap-2 text-slate-300">
              <Music className="h-3.5 w-3.5 text-violet-400 shrink-0" />
              {selectedAudioFile ? (
                <span className="text-emerald-300 font-medium">
                  Audio attached: {selectedAudioFile.name} ({formatFileSize(selectedAudioFile.size)})
                </span>
              ) : (
                <span className="text-slate-400">
                  Video-only file (e.g. <code className="text-slate-300">.f399.mp4</code>)? Attach separate audio (optional) — or generate directly with AI visual mode.
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {selectedAudioFile && (
                <button
                  type="button"
                  onClick={() => setSelectedAudioFile(null)}
                  className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2 py-1 text-[11px] text-slate-300 hover:bg-white/10 cursor-pointer"
                >
                  <X className="h-3 w-3" />
                  Clear
                </button>
              )}
              <button
                type="button"
                onClick={() => audioInputRef.current?.click()}
                className="rounded-lg border border-violet-500/35 bg-violet-500/15 px-2.5 py-1 text-[11px] font-medium text-violet-200 hover:bg-violet-500/25 cursor-pointer"
              >
                {selectedAudioFile ? 'Change Audio' : 'Attach Audio'}
              </button>
            </div>
          </div>

          <div className="mt-3 flex flex-col sm:flex-row gap-2.5">
            <input
              type="text"
              placeholder="Project title (optional)"
              value={projectName}
              onChange={(e) => setProjectName(e.target.value)}
              className="flex-1 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-violet-500 focus:outline-none"
            />
            <button
              type="button"
              onClick={handleUploadSubmit}
              disabled={!selectedFile || uploadProgress !== null}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-violet-600/25 transition hover:from-violet-500 hover:to-blue-500 disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer"
            >
              <Sparkles className="h-4 w-4" />
              {uploadProgress !== null ? `Uploading ${uploadProgress}%` : 'Generate Shorts'}
            </button>
          </div>

          {uploadProgress !== null && (
            <div className="mt-3">
              <div className="mb-1 flex justify-between text-xs text-slate-400">
                <span>Uploading video to server...</span>
                <span>{uploadProgress}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-white/10">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-violet-500 to-blue-500 transition-all duration-200"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
            </div>
          )}
        </div>

        {/* Authorized URL Import */}
        <form
          onSubmit={handleUrlImport}
          className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-white/10 bg-white/[0.02] p-4"
        >
          <div>
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-white">
              <Link2 className="h-4 w-4 text-blue-400" />
              Authorized Video URL Import
            </div>
            <p className="mb-3 text-xs leading-relaxed text-slate-400">
              Paste a direct MP4/MOV media URL you own or have permission to reuse. YouTube watch links are checked via official YouTube Data API v3 metadata only (we never bypass DRM or ToS).
            </p>
            <input
              type="url"
              placeholder="https://example.com/my-owned-video.mp4"
              value={videoUrl}
              onChange={(e) => setVideoUrl(e.target.value)}
              className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
            />
          </div>

          <button
            type="submit"
            disabled={importingUrl || !videoUrl.trim()}
            className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-xl border border-blue-500/40 bg-blue-500/15 px-4 py-2.5 text-sm font-semibold text-blue-200 transition hover:bg-blue-500/25 disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer"
          >
            <Link2 className="h-4 w-4" />
            {importingUrl ? 'Validating & Importing...' : 'Import Authorized URL'}
          </button>
        </form>
      </div>
    </div>
  );
};
