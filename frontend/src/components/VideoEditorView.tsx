import React, { useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  Crop,
  Download,
  Loader2,
  Mic,
  Music,
  Palette,
  RefreshCw,
  Scissors,
  ShieldCheck,
  Sparkles,
  Square,
  Subtitles,
  Type,
  Upload,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  CaptionPosition,
  CaptionStyle,
  ClipMetadata,
  FramingMode,
  MusicPreset,
  ProjectRecord,
  TranscriptSegment,
  TransformativeAudioMode,
  TransformativeSettings,
  TransitionStyle,
} from '../types';

interface VideoEditorViewProps {
  project: ProjectRecord;
  clip: ClipMetadata;
  onClipUpdated: (updated: ClipMetadata) => void;
  onBack: () => void;
}

type EditorTab = 'trim' | 'music' | 'captions' | 'subtitles' | 'transformative' | 'metadata';

const FONT_OPTIONS = ['Montserrat', 'Poppins', 'Inter', 'Nirmala UI', 'Arial'];
const COLOR_PRESETS = ['#FFFFFF', '#A855F7', '#3B82F6', '#FACC15', '#10B981', '#F43F5E'];

const DEFAULT_TRANSFORMATIVE: TransformativeSettings = {
  enabled: false,
  audio_mode: 'commentary_mix',
  voice_source: 'ai',
  voice_id: 'en-male',
  commentary_text: '',
  intro_hook_text: '',
  include_royalty_free_music: true,
  recorded_audio_filename: '',
};

export const VideoEditorView: React.FC<VideoEditorViewProps> = ({
  project,
  clip,
  onClipUpdated,
  onBack,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const recordedChunksRef = useRef<Blob[]>([]);

  const [activeTab, setActiveTab] = useState<EditorTab>('trim');
  const [currentTime, setCurrentTime] = useState(0);

  const [startTime, setStartTime] = useState(clip.start_time);
  const [endTime, setEndTime] = useState(clip.end_time);
  const [framingMode, setFramingMode] = useState<FramingMode>(clip.framing_mode);
  const [customFocusX, setCustomFocusX] = useState(clip.custom_focus_x);
  const [transitionStyle, setTransitionStyle] = useState<TransitionStyle>(
    clip.transition_style || 'smooth_dissolve'
  );
  const [musicPreset, setMusicPreset] = useState<MusicPreset>(
    clip.music_preset || 'trending_lofi'
  );
  const [musicVolume, setMusicVolume] = useState<number>(clip.music_volume ?? 0.28);
  const [customMusicFilename, setCustomMusicFilename] = useState<string>(
    clip.custom_music_filename || ''
  );
  const [uploadingMusic, setUploadingMusic] = useState(false);
  const [captionStyle, setCaptionStyle] = useState<CaptionStyle>(clip.caption_style);
  const [segments, setSegments] = useState<TranscriptSegment[]>(clip.subtitle_segments);
  const [transformative, setTransformative] = useState<TransformativeSettings>(
    clip.transformative || DEFAULT_TRANSFORMATIVE
  );

  const [isRecording, setIsRecording] = useState(false);
  const [recordingSec, setRecordingSec] = useState(0);
  const recTimerRef = useRef<number | null>(null);
  const [autoFillingAI, setAutoFillingAI] = useState(false);
  const [uploadingVoice, setUploadingVoice] = useState(false);

  const [title, setTitle] = useState(clip.title);
  const [description, setDescription] = useState(clip.description);
  const [hashtagsText, setHashtagsText] = useState(clip.hashtags.join(' '));
  const [keywordsText, setKeywordsText] = useState(clip.keywords.join(', '));

  const [saving, setSaving] = useState(false);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const maxDuration = project.video_info?.duration || clip.end_time + 30;

  // Live active caption preview synced to HTML5 video time
  const activePreviewWords = useMemo(() => {
    const allWords = segments.flatMap((s) => s.words);
    const activeIdx = allWords.findIndex((w) => currentTime >= w.start && currentTime <= w.end);
    if (activeIdx === -1) return null;
    const chunkSize = captionStyle.words_per_line || 4;
    const chunkStart = Math.floor(activeIdx / chunkSize) * chunkSize;
    return {
      chunk: allWords.slice(chunkStart, chunkStart + chunkSize),
      activeWordIndex: activeIdx - chunkStart,
    };
  }, [segments, currentTime, captionStyle.words_per_line]);

  const handleSegmentTextChange = (segId: number, newText: string) => {
    setSegments((prev) =>
      prev.map((seg) => {
        if (seg.id !== segId) return seg;
        const tokens = newText.trim().split(/\s+/).filter(Boolean);
        const step = Math.max(0.1, (seg.end - seg.start) / Math.max(1, tokens.length));
        const words = tokens.map((tok, i) => ({
          word: tok,
          start: Number((seg.start + i * step).toFixed(3)),
          end: Number(Math.min(seg.end, seg.start + (i + 1) * step).toFixed(3)),
          is_keyword: clip.keywords.some((k) => tok.toLowerCase().includes(k.toLowerCase())),
        }));
        return { ...seg, text: newText, words };
      })
    );
  };

  const handleRegenerate = async () => {
    setError(null);
    setStatusNote(null);
    if (endTime <= startTime + 1) {
      setError('End time must be at least 1 second after start time.');
      return;
    }
    setSaving(true);
    try {
      const updated = await api.regenerateClip(project.id, clip.id, {
        title: title.trim(),
        description: description.trim(),
        hashtags: hashtagsText
          .split(/\s+/)
          .map((t) => t.trim())
          .filter(Boolean)
          .map((t) => (t.startsWith('#') ? t : `#${t}`)),
        keywords: keywordsText
          .split(',')
          .map((k) => k.trim())
          .filter(Boolean),
        start_time: startTime,
        end_time: endTime,
        framing_mode: framingMode,
        custom_focus_x: customFocusX,
        transition_style: transitionStyle,
        music_preset: musicPreset,
        music_volume: musicVolume,
        caption_style: captionStyle,
        subtitle_segments: segments,
        transformative,
      });
      onClipUpdated(updated);
      setSegments(updated.subtitle_segments);
      if (updated.transformative) setTransformative(updated.transformative);
      if (updated.custom_music_filename !== undefined) {
        setCustomMusicFilename(updated.custom_music_filename);
      }
      setStatusNote(
        transformative.enabled
          ? 'Clip re-rendered with transitions, background song, commentary & captions!'
          : 'Clip re-rendered in 1080×1920 with updated framing, transition & background song!'
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to regenerate clip.');
    } finally {
      setSaving(false);
    }
  };

  const handleAutoFillCommentary = async () => {
    setError(null);
    setStatusNote(null);
    setAutoFillingAI(true);
    try {
      const updated = await api.autoMakeClipTransformative(project.id, clip.id, false);
      if (updated.transformative) {
        setTransformative(updated.transformative);
        onClipUpdated(updated);
      }
      setStatusNote('AI commentary & intro hook generated! Click Regenerate Clip to bake into MP4.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate AI commentary.');
    } finally {
      setAutoFillingAI(false);
    }
  };

  const uploadVoiceBlob = async (blob: Blob, filename: string) => {
    setUploadingVoice(true);
    setError(null);
    try {
      const updated = await api.uploadClipVoiceover(project.id, clip.id, blob, filename);
      if (updated.transformative) {
        setTransformative((prev) => ({
          ...prev,
          ...updated.transformative,
          enabled: true,
          voice_source: 'recorded',
        }));
        onClipUpdated(updated);
      }
      setStatusNote('Recorded voiceover uploaded! Click Regenerate Clip to mix it into the video.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to upload voiceover.');
    } finally {
      setUploadingVoice(false);
    }
  };

  const handleStartRecording = async () => {
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      recordedChunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) recordedChunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        if (recTimerRef.current) window.clearInterval(recTimerRef.current);
        const blob = new Blob(recordedChunksRef.current, { type: 'audio/webm' });
        uploadVoiceBlob(blob, 'mic_commentary.webm');
      };
      recorder.start();
      mediaRecorderRef.current = recorder;
      setIsRecording(true);
      setRecordingSec(0);
      recTimerRef.current = window.setInterval(() => setRecordingSec((s) => s + 1), 1000);
    } catch {
      setError('Microphone permission denied or unavailable. You can upload an audio file instead.');
    }
  };

  const handleUploadMusic = async (file: File) => {
    setUploadingMusic(true);
    setError(null);
    setStatusNote(null);
    try {
      const updated = await api.uploadClipMusic(project.id, clip.id, file);
      setMusicPreset('custom');
      setCustomMusicFilename(updated.custom_music_filename || file.name);
      onClipUpdated(updated);
      setStatusNote('Custom background song uploaded! Click Regenerate Clip to mix it under your voice.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to upload custom song.');
    } finally {
      setUploadingMusic(false);
    }
  };

  const handleStopRecording = () => {
    if (mediaRecorderRef.current && isRecording) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-white/10 cursor-pointer"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Clips
        </button>

        <div className="flex items-center gap-2.5">
          <a
            href={api.getClipDownloadUrl(project.id, clip.id)}
            download
            className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/5 px-4 py-2 text-xs font-semibold text-white hover:bg-white/10"
          >
            <Download className="h-4 w-4" />
            Download MP4
          </a>
          <button
            type="button"
            onClick={handleRegenerate}
            disabled={saving}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-5 py-2 text-xs font-semibold text-white shadow-lg shadow-violet-600/25 hover:from-violet-500 hover:to-blue-500 disabled:opacity-50 cursor-pointer"
          >
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
            {saving ? 'Rendering MP4...' : 'Regenerate Clip'}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
          {error}
        </div>
      )}
      {statusNote && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-xs text-emerald-200">
          <CheckCircle2 className="h-4 w-4 text-emerald-400" />
          <span>{statusNote}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Live 9:16 Video Preview */}
        <div className="lg:col-span-5 flex flex-col items-center rounded-2xl border border-white/10 bg-[#0e101b]/90 p-5">
          <div className="mb-3 flex w-full items-center justify-between text-xs text-slate-400">
            <span>Live 9:16 Preview (1080×1920)</span>
            <span>Duration: {(endTime - startTime).toFixed(1)}s</span>
          </div>

          <div className="relative aspect-[9/16] w-full max-w-[300px] overflow-hidden rounded-2xl border border-white/15 bg-black shadow-2xl">
            <video
              ref={videoRef}
              key={clip.updated_at}
              src={api.getClipStreamUrl(project.id, clip.id, clip.updated_at)}
              controls
              controlsList="nodownload"
              playsInline
              onTimeUpdate={() => setCurrentTime(videoRef.current?.currentTime || 0)}
              className="h-full w-full object-contain"
            />

            {/* Live Style Preview Badge Overlay */}
            {activePreviewWords && (
              <div
                className={`pointer-events-none absolute inset-x-3 flex flex-wrap justify-center gap-1.5 text-center font-extrabold drop-shadow-[0_2px_6px_rgba(0,0,0,0.95)] ${
                  captionStyle.position === 'top'
                    ? 'top-10'
                    : captionStyle.position === 'middle'
                    ? 'top-1/2 -translate-y-1/2'
                    : 'bottom-14'
                }`}
                style={{
                  fontFamily: captionStyle.font_family,
                  fontSize: `${Math.max(13, Math.round(captionStyle.font_size / 3.2))}px`,
                }}
              >
                {activePreviewWords.chunk.map((w, idx) => (
                  <span
                    key={`${w.start}-${idx}`}
                    style={{
                      color:
                        idx === activePreviewWords.activeWordIndex
                          ? captionStyle.highlight_color
                          : captionStyle.primary_color,
                      transform: idx === activePreviewWords.activeWordIndex ? 'scale(1.08)' : 'scale(1)',
                    }}
                  >
                    {captionStyle.uppercase ? w.word.toUpperCase() : w.word}
                  </span>
                ))}
              </div>
            )}
          </div>
          <p className="mt-3 text-[11px] text-slate-500 text-center">
            Caption style changes preview live above and are burned into the exported MP4 when you click Regenerate Clip.
          </p>
        </div>

        {/* Right: Studio Controls */}
        <div className="lg:col-span-7 rounded-2xl border border-white/10 bg-[#0e101b]/90 p-5">
          {/* Tabs */}
          <div className="mb-5 flex flex-wrap gap-2 border-b border-white/10 pb-3">
            {[
              { id: 'trim', label: 'Trim & Framing', icon: Scissors },
              { id: 'music', label: 'Music & Transitions', icon: Music },
              { id: 'captions', label: 'Caption Style', icon: Palette },
              { id: 'subtitles', label: 'Edit Subtitles', icon: Subtitles },
              { id: 'transformative', label: 'Copyright-Safe', icon: ShieldCheck },
              { id: 'metadata', label: 'Title & Tags', icon: Type },
            ].map((tab) => {
              const Icon = tab.icon;
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id as EditorTab)}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition cursor-pointer ${
                    active
                      ? 'bg-violet-600/25 text-violet-200 border border-violet-500/40'
                      : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {tab.label}
                </button>
              );
            })}
          </div>

          {activeTab === 'trim' && (
            <div className="space-y-5">
              <div>
                <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
                  <Scissors className="h-4 w-4 text-violet-400" />
                  Trim Clip Boundaries
                </h3>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
                    <label className="mb-1.5 block text-xs text-slate-400">
                      Start Time (sec)
                    </label>
                    <input
                      type="number"
                      step="0.5"
                      min={0}
                      max={Math.max(0, endTime - 2)}
                      value={startTime}
                      onChange={(e) => setStartTime(Number(e.target.value))}
                      className="w-full rounded-lg border border-white/10 bg-[#07080d] px-3 py-2 text-sm text-white"
                    />
                    <input
                      type="range"
                      min={0}
                      max={Math.max(0, endTime - 2)}
                      step={0.5}
                      value={startTime}
                      onChange={(e) => setStartTime(Number(e.target.value))}
                      className="mt-2 w-full accent-violet-500"
                    />
                  </div>

                  <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
                    <label className="mb-1.5 block text-xs text-slate-400">
                      End Time (sec)
                    </label>
                    <input
                      type="number"
                      step="0.5"
                      min={startTime + 2}
                      max={maxDuration}
                      value={endTime}
                      onChange={(e) => setEndTime(Number(e.target.value))}
                      className="w-full rounded-lg border border-white/10 bg-[#07080d] px-3 py-2 text-sm text-white"
                    />
                    <input
                      type="range"
                      min={startTime + 2}
                      max={maxDuration}
                      step={0.5}
                      value={endTime}
                      onChange={(e) => setEndTime(Number(e.target.value))}
                      className="mt-2 w-full accent-blue-500"
                    />
                  </div>
                </div>
              </div>

              <div>
                <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
                  <Crop className="h-4 w-4 text-blue-400" />
                  9:16 Video Framing & Speaker Focus
                </h3>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
                  {(['fit_blur', 'split_stack', 'auto', 'center', 'left', 'right', 'custom'] as FramingMode[]).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setFramingMode(mode)}
                      className={`rounded-xl border px-2.5 py-2 text-xs font-semibold capitalize cursor-pointer ${
                        framingMode === mode
                          ? 'border-blue-500 bg-blue-500/20 text-blue-200'
                          : 'border-white/10 bg-white/5 text-slate-400 hover:text-white'
                      }`}
                    >
                      {mode === 'fit_blur'
                        ? 'Full Screen'
                        : mode === 'split_stack'
                        ? '2-Cam Split'
                        : mode === 'auto'
                        ? 'Auto Face'
                        : mode}
                    </button>
                  ))}
                </div>

                {framingMode === 'custom' && (
                  <div className="mt-3 rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
                    <div className="mb-1 flex justify-between text-xs text-slate-400">
                      <span>Horizontal Crop Focus</span>
                      <span>{Math.round(customFocusX * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.02}
                      value={customFocusX}
                      onChange={(e) => setCustomFocusX(Number(e.target.value))}
                      className="w-full accent-blue-500"
                    />
                  </div>
                )}
              </div>
            </div>
          )}

          {activeTab === 'music' && (
            <div className="space-y-5">
              <div>
                <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-white">
                  <Sparkles className="h-4 w-4 text-fuchsia-400" />
                  Clip Transition Style
                </h3>
                <p className="mb-3 text-xs text-slate-400">
                  Smooth visual transition + chime between intro hook and main speaker, plus dynamic zoom settle.
                </p>
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  {[
                    { id: 'smooth_dissolve', label: 'Smooth Dissolve' },
                    { id: 'slide_up', label: 'Slide Up' },
                    { id: 'zoom_whip', label: 'Zoom Pulse' },
                    { id: 'none', label: 'Direct Cut' },
                  ].map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => setTransitionStyle(t.id as TransitionStyle)}
                      className={`rounded-xl border px-3 py-2.5 text-xs font-semibold cursor-pointer ${
                        transitionStyle === t.id
                          ? 'border-fuchsia-500 bg-fuchsia-500/20 text-fuchsia-200'
                          : 'border-white/10 bg-white/5 text-slate-400 hover:text-white'
                      }`}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="border-t border-white/10 pt-4">
                <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-white">
                  <Music className="h-4 w-4 text-emerald-400" />
                  Slow Background Song (Auto-Ducked Under Voice)
                </h3>
                <p className="mb-3 text-xs text-slate-400">
                  Built-in trending slow songs are added automatically and gently duck underneath speech. Or upload your own MP3/WAV song below.
                </p>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {[
                    { id: 'trending_lofi', label: 'Trending Slow Lo-Fi (Auto)', badge: 'Default' },
                    { id: 'emotional_piano', label: 'Emotional Slow Piano', badge: 'Warm' },
                    { id: 'cinematic_focus', label: 'Cinematic Deep Focus', badge: 'Podcast' },
                    { id: 'custom', label: 'My Custom Song', badge: customMusicFilename ? 'Uploaded' : 'Upload' },
                    { id: 'none', label: 'No Background Music', badge: 'Mute' },
                  ].map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setMusicPreset(m.id as MusicPreset)}
                      className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-left text-xs font-semibold cursor-pointer ${
                        musicPreset === m.id
                          ? 'border-emerald-500 bg-emerald-500/20 text-emerald-200'
                          : 'border-white/10 bg-white/5 text-slate-300 hover:text-white'
                      }`}
                    >
                      <span>{m.label}</span>
                      <span className="rounded bg-black/40 px-1.5 py-0.5 text-[10px] text-slate-400">
                        {m.badge}
                      </span>
                    </button>
                  ))}
                </div>

                {/* Custom Song Upload */}
                <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
                  <div>
                    <p className="text-xs font-semibold text-white">Upload Custom Background Song</p>
                    <p className="text-[11px] text-slate-400">
                      MP3, WAV, M4A, AAC, OGG, FLAC (max 25 MB) — loops smoothly under speech.
                    </p>
                    {customMusicFilename && (
                      <p className="mt-1 text-[11px] text-emerald-300">
                        Ready: {customMusicFilename}
                      </p>
                    )}
                  </div>
                  <label className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 cursor-pointer">
                    {uploadingMusic ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Upload className="h-3.5 w-3.5" />
                    )}
                    {uploadingMusic ? 'Uploading...' : 'Choose Song File'}
                    <input
                      type="file"
                      accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,.webm"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) handleUploadMusic(f);
                      }}
                    />
                  </label>
                </div>

                {/* Music Volume Slider */}
                {musicPreset !== 'none' && (
                  <div className="mt-4 rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
                    <div className="mb-1 flex justify-between text-xs text-slate-400">
                      <span>Background Music Volume</span>
                      <span>{Math.round(musicVolume * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.05}
                      max={0.60}
                      step={0.02}
                      value={musicVolume}
                      onChange={(e) => setMusicVolume(Number(e.target.value))}
                      className="w-full accent-emerald-500"
                    />
                  </div>
                )}
              </div>
            </div>
          )}

          {activeTab === 'captions' && (
            <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-400">
                    Font Family (English & Hindi)
                  </label>
                  <select
                    value={captionStyle.font_family}
                    onChange={(e) =>
                      setCaptionStyle({ ...captionStyle, font_family: e.target.value })
                    }
                    className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2.5 text-sm text-white"
                  >
                    {FONT_OPTIONS.map((font) => (
                      <option key={font} value={font}>
                        {font}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-400">
                    Vertical Position
                  </label>
                  <div className="grid grid-cols-3 gap-2">
                    {(['top', 'middle', 'bottom'] as CaptionPosition[]).map((pos) => (
                      <button
                        key={pos}
                        type="button"
                        onClick={() => setCaptionStyle({ ...captionStyle, position: pos })}
                        className={`rounded-xl border py-2 text-xs font-semibold capitalize cursor-pointer ${
                          captionStyle.position === pos
                            ? 'border-violet-500 bg-violet-500/20 text-violet-200'
                            : 'border-white/10 bg-white/5 text-slate-400'
                        }`}
                      >
                        {pos}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-400">
                    Primary Text Color
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      type="color"
                      value={captionStyle.primary_color}
                      onChange={(e) =>
                        setCaptionStyle({ ...captionStyle, primary_color: e.target.value })
                      }
                      className="h-9 w-12 cursor-pointer rounded border border-white/10 bg-transparent"
                    />
                    <div className="flex gap-1.5">
                      {COLOR_PRESETS.map((c) => (
                        <button
                          key={`p-${c}`}
                          type="button"
                          onClick={() => setCaptionStyle({ ...captionStyle, primary_color: c })}
                          className="h-6 w-6 rounded-full border border-white/20 cursor-pointer"
                          style={{ backgroundColor: c }}
                        />
                      ))}
                    </div>
                  </div>
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-400">
                    Active Word Highlight Color
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      type="color"
                      value={captionStyle.highlight_color}
                      onChange={(e) =>
                        setCaptionStyle({ ...captionStyle, highlight_color: e.target.value })
                      }
                      className="h-9 w-12 cursor-pointer rounded border border-white/10 bg-transparent"
                    />
                    <div className="flex gap-1.5">
                      {COLOR_PRESETS.map((c) => (
                        <button
                          key={`h-${c}`}
                          type="button"
                          onClick={() => setCaptionStyle({ ...captionStyle, highlight_color: c })}
                          className="h-6 w-6 rounded-full border border-white/20 cursor-pointer"
                          style={{ backgroundColor: c }}
                        />
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <div className="mb-1 flex justify-between text-xs text-slate-400">
                    <span>Font Size</span>
                    <span>{captionStyle.font_size}px</span>
                  </div>
                  <input
                    type="range"
                    min={36}
                    max={96}
                    value={captionStyle.font_size}
                    onChange={(e) =>
                      setCaptionStyle({ ...captionStyle, font_size: Number(e.target.value) })
                    }
                    className="w-full accent-violet-500"
                  />
                </div>

                <div className="flex items-center justify-between rounded-xl border border-white/10 bg-white/[0.02] px-4 py-2.5">
                  <span className="text-xs font-medium text-slate-300">Uppercase Captions</span>
                  <input
                    type="checkbox"
                    checked={captionStyle.uppercase}
                    onChange={(e) =>
                      setCaptionStyle({ ...captionStyle, uppercase: e.target.checked })
                    }
                    className="h-4 w-4 accent-violet-500 cursor-pointer"
                  />
                </div>
              </div>
            </div>
          )}

          {activeTab === 'subtitles' && (
            <div className="space-y-3 max-h-[420px] overflow-y-auto pr-1">
              {segments.length === 0 ? (
                <p className="text-xs text-slate-400">No subtitle segments available for this clip.</p>
              ) : (
                segments.map((seg) => (
                  <div
                    key={seg.id}
                    className="rounded-xl border border-white/10 bg-white/[0.02] p-3"
                  >
                    <div className="mb-1.5 flex items-center justify-between text-[11px] text-slate-400">
                      <span>Segment #{seg.id}</span>
                      <span>
                        {seg.start.toFixed(2)}s → {seg.end.toFixed(2)}s
                      </span>
                    </div>
                    <textarea
                      rows={2}
                      value={seg.text}
                      onChange={(e) => handleSegmentTextChange(seg.id, e.target.value)}
                      className="w-full rounded-lg border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white focus:border-violet-500 focus:outline-none"
                    />
                  </div>
                ))
              )}
            </div>
          )}

          {activeTab === 'transformative' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/25 bg-emerald-500/10 p-3.5">
                <div>
                  <h3 className="flex items-center gap-1.5 text-sm font-semibold text-emerald-200">
                    <ShieldCheck className="h-4 w-4 text-emerald-400" />
                    Copyright-Safe Transformative Mode
                  </h3>
                  <p className="text-[11px] text-emerald-200/80">
                    Add AI or recorded voiceover commentary, intro hook banner, and procedural royalty-free music.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={handleAutoFillCommentary}
                    disabled={autoFillingAI}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                  >
                    {autoFillingAI ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    Auto-Generate with AI
                  </button>
                  <input
                    type="checkbox"
                    aria-label="Enable Copyright-Safe Mode"
                    checked={transformative.enabled}
                    onChange={(e) =>
                      setTransformative({ ...transformative, enabled: e.target.checked })
                    }
                    className="h-4 w-4 accent-emerald-500 cursor-pointer"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-400">
                  Intro Hook Overlay Banner (Top of Video)
                </label>
                <input
                  type="text"
                  placeholder="e.g., Watch this critical mindset shift!"
                  value={transformative.intro_hook_text}
                  onChange={(e) =>
                    setTransformative({
                      ...transformative,
                      enabled: true,
                      intro_hook_text: e.target.value,
                    })
                  }
                  className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2 text-sm text-white"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-400">
                  Audio Mixing Strategy
                </label>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                  {[
                    { id: 'commentary_mix', label: 'Commentary + Dimmed Original' },
                    { id: 'royalty_free_replace', label: '100% Royalty-Free Replace' },
                    { id: 'original', label: 'Original Audio Only' },
                  ].map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() =>
                        setTransformative({
                          ...transformative,
                          enabled: m.id !== 'original' || transformative.enabled,
                          audio_mode: m.id as TransformativeAudioMode,
                        })
                      }
                      className={`rounded-xl border px-3 py-2 text-xs font-semibold cursor-pointer ${
                        transformative.audio_mode === m.id
                          ? 'border-emerald-500 bg-emerald-500/20 text-emerald-200'
                          : 'border-white/10 bg-white/5 text-slate-400'
                      }`}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-400">
                    Voice Source
                  </label>
                  <select
                    value={transformative.voice_source}
                    onChange={(e) =>
                      setTransformative({
                        ...transformative,
                        enabled: true,
                        voice_source: e.target.value as 'ai' | 'recorded',
                      })
                    }
                    className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
                  >
                    <option value="ai">AI Neural Voiceover (Free)</option>
                    <option value="recorded">My Recorded / Uploaded Voice</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-400">
                    AI Voice Artist
                  </label>
                  <select
                    value={transformative.voice_id}
                    disabled={transformative.voice_source !== 'ai'}
                    onChange={(e) =>
                      setTransformative({ ...transformative, voice_id: e.target.value })
                    }
                    className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white disabled:opacity-45"
                  >
                    <option value="en-male">Andrew (English Male)</option>
                    <option value="en-female">Aria (English Female)</option>
                    <option value="hi-male">Madhur (Hindi Male)</option>
                    <option value="hi-female">Swara (Hindi Female)</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-400">
                  Voiceover Commentary Script (Spoken & Captioned)
                </label>
                <textarea
                  rows={3}
                  placeholder="Write your commentary or click Auto-Generate with AI..."
                  value={transformative.commentary_text}
                  onChange={(e) =>
                    setTransformative({
                      ...transformative,
                      enabled: true,
                      commentary_text: e.target.value,
                    })
                  }
                  className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2 text-xs text-white"
                />
              </div>

              {/* Record or Upload Custom Voice */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.02] p-3">
                <div className="flex items-center gap-2">
                  {isRecording ? (
                    <button
                      type="button"
                      onClick={handleStopRecording}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white cursor-pointer"
                    >
                      <Square className="h-3.5 w-3.5" />
                      Stop ({recordingSec}s)
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={handleStartRecording}
                      disabled={uploadingVoice}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-violet-500/40 bg-violet-500/15 px-3 py-1.5 text-xs font-semibold text-violet-200 hover:bg-violet-500/25 cursor-pointer"
                    >
                      <Mic className="h-3.5 w-3.5" />
                      {uploadingVoice ? 'Uploading...' : 'Record Mic Voice'}
                    </button>
                  )}

                  <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-slate-300 hover:bg-white/10 cursor-pointer">
                    <Upload className="h-3.5 w-3.5" />
                    Upload Audio
                    <input
                      type="file"
                      accept=".mp3,.wav,.webm,.m4a,.ogg"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) uploadVoiceBlob(f, f.name);
                      }}
                    />
                  </label>
                </div>

                {transformative.recorded_audio_filename && (
                  <span className="text-[11px] text-emerald-300">
                    Voice ready: {transformative.recorded_audio_filename}
                  </span>
                )}
              </div>

              <label className="flex items-center justify-between rounded-xl border border-white/10 bg-white/[0.02] px-3.5 py-2.5 text-xs text-slate-300 cursor-pointer">
                <span className="flex items-center gap-2">
                  <Music className="h-4 w-4 text-emerald-400" />
                  Add Procedural Royalty-Free Ambient Music Bed
                </span>
                <input
                  type="checkbox"
                  checked={transformative.include_royalty_free_music}
                  onChange={(e) =>
                    setTransformative({
                      ...transformative,
                      enabled: true,
                      include_royalty_free_music: e.target.checked,
                    })
                  }
                  className="h-4 w-4 accent-emerald-500"
                />
              </label>
            </div>
          )}

          {activeTab === 'metadata' && (
            <div className="space-y-4">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-400">
                  YouTube Shorts Title
                </label>
                <input
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2.5 text-sm text-white"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-400">
                  Short Description
                </label>
                <textarea
                  rows={3}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2.5 text-sm text-white"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-400">
                  Hashtags (space separated)
                </label>
                <input
                  type="text"
                  value={hashtagsText}
                  onChange={(e) => setHashtagsText(e.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2.5 text-sm text-white"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-400">
                  Highlighted Keywords (comma separated)
                </label>
                <input
                  type="text"
                  value={keywordsText}
                  onChange={(e) => setKeywordsText(e.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2.5 text-sm text-white"
                />
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
