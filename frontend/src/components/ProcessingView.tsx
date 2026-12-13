import React from 'react';
import {
  AlertTriangle,
  AudioLines,
  Brain,
  CheckCircle2,
  Film,
  Loader2,
  RefreshCw,
  Scissors,
  Sparkles,
} from 'lucide-react';
import type { ProcessingStage, ProjectRecord } from '../types';

interface ProcessingViewProps {
  project: ProjectRecord;
  onRetry: () => void;
  onViewClips: () => void;
  onGoSettings: () => void;
}

const PIPELINE_STEPS: {
  key: ProcessingStage;
  title: string;
  desc: string;
  icon: React.ComponentType<{ className?: string }>;
}[] = [
  {
    key: 'extracting_audio',
    title: 'FFmpeg Audio Extraction',
    desc: 'Converting source video audio to 16kHz mono WAV for clean speech recognition.',
    icon: AudioLines,
  },
  {
    key: 'transcribing',
    title: 'Whisper Speech-to-Text',
    desc: 'Generating word-level timestamps in English or Hindi.',
    icon: Sparkles,
  },
  {
    key: 'analyzing_highlights',
    title: 'Gemini AI Highlight Detection',
    desc: 'Scoring hooks, facts, opinions, storytelling & generating non-clickbait titles.',
    icon: Brain,
  },
  {
    key: 'generating_clips',
    title: '9:16 Face-Tracked Rendering & Captions',
    desc: 'Cropping to 1080×1920 vertical Shorts with animated word-highlighted subtitles.',
    icon: Scissors,
  },
];

const STAGE_ORDER: ProcessingStage[] = [
  'queued',
  'extracting_audio',
  'transcribing',
  'analyzing_highlights',
  'generating_clips',
  'completed',
];

export const ProcessingView: React.FC<ProcessingViewProps> = ({
  project,
  onRetry,
  onViewClips,
  onGoSettings,
}) => {
  const currentIdx = STAGE_ORDER.indexOf(project.stage);
  const isFailed = project.stage === 'failed';
  const isDone = project.stage === 'completed';

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="rounded-2xl border border-white/10 bg-[#0e101b]/90 p-6 shadow-2xl">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-violet-500/30 bg-violet-500/10 px-3 py-1 text-xs font-medium text-violet-300">
              <Film className="h-3.5 w-3.5" />
              AI Video Pipeline
            </span>
            <h2 className="mt-2 text-xl font-bold text-white">{project.name}</h2>
            {project.video_info && (
              <p className="mt-1 text-xs text-slate-400">
                {project.video_info.width}×{project.video_info.height} • {project.video_info.duration}s •{' '}
                {(project.video_info.size_bytes / (1024 * 1024)).toFixed(1)} MB
              </p>
            )}
          </div>

          <div className="text-right">
            <div className="text-2xl font-extrabold text-white">{project.progress}%</div>
            <div className="text-xs text-slate-400 capitalize">{project.stage.replace('_', ' ')}</div>
          </div>
        </div>

        {/* Progress Bar */}
        <div className="mt-5 h-3 w-full overflow-hidden rounded-full bg-white/10">
          <div
            className={`h-full rounded-full transition-all duration-500 ${
              isFailed
                ? 'bg-rose-500'
                : isDone
                ? 'bg-emerald-500'
                : 'bg-gradient-to-r from-violet-500 via-fuchsia-500 to-blue-500'
            }`}
            style={{ width: `${Math.max(4, project.progress)}%` }}
          />
        </div>
        <p className="mt-2.5 text-sm text-slate-300">{project.status_message}</p>

        {isFailed && project.error_message && (
          <div className="mt-4 rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
              <div className="space-y-2">
                <p className="font-semibold text-rose-100">Processing Stopped</p>
                <p className="text-xs leading-relaxed text-rose-200/90">{project.error_message}</p>
                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    type="button"
                    onClick={onRetry}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-500 cursor-pointer"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Retry Processing
                  </button>
                  <button
                    type="button"
                    onClick={onGoSettings}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/10 cursor-pointer"
                  >
                    Check API Keys & Settings
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Step Checklist */}
        <div className="mt-6 space-y-3">
          {PIPELINE_STEPS.map((step) => {
            const Icon = step.icon;
            const stepIdx = STAGE_ORDER.indexOf(step.key);
            const completed = isDone || (!isFailed && currentIdx > stepIdx);
            const active = !isFailed && !isDone && currentIdx === stepIdx;

            return (
              <div
                key={step.key}
                className={`flex items-center gap-4 rounded-xl border p-4 transition ${
                  active
                    ? 'border-violet-500/50 bg-violet-500/10'
                    : completed
                    ? 'border-emerald-500/25 bg-emerald-500/5'
                    : 'border-white/5 bg-white/[0.02] opacity-65'
                }`}
              >
                <div
                  className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border ${
                    completed
                      ? 'border-emerald-500/40 bg-emerald-500/20 text-emerald-300'
                      : active
                      ? 'border-violet-500/40 bg-violet-500/20 text-violet-300'
                      : 'border-white/10 bg-white/5 text-slate-400'
                  }`}
                >
                  {completed ? (
                    <CheckCircle2 className="h-5 w-5" />
                  ) : active ? (
                    <Loader2 className="h-5 w-5 animate-spin" />
                  ) : (
                    <Icon className="h-5 w-5" />
                  )}
                </div>
                <div>
                  <h3 className="text-sm font-semibold text-white">{step.title}</h3>
                  <p className="text-xs text-slate-400">{step.desc}</p>
                </div>
              </div>
            );
          })}
        </div>

        {isDone && (
          <div className="mt-6 flex justify-end">
            <button
              type="button"
              onClick={onViewClips}
              className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-violet-600/25 hover:from-violet-500 hover:to-blue-500 cursor-pointer"
            >
              <Sparkles className="h-4 w-4" />
              Preview {project.clips.length} Generated Shorts
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
