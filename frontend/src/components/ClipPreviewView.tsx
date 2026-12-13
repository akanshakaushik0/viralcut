import React, { useState } from 'react';
import {
  Archive,
  Check,
  Copy,
  Download,
  Flame,
  Hash,
  Loader2,
  Maximize2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Wand2,
} from 'lucide-react';
import { api } from '../api/client';
import type { ClipMetadata, MasterShort, ProjectRecord } from '../types';

interface ClipPreviewViewProps {
  project: ProjectRecord;
  onEditClip: (clip: ClipMetadata) => void;
  onClipUpdated: (updated: ClipMetadata) => void;
  onMasterUpdated: (updated: MasterShort) => void;
  onProjectUpdated?: (updated: ProjectRecord) => void;
}

export const ClipPreviewView: React.FC<ClipPreviewViewProps> = ({
  project,
  onEditClip,
  onClipUpdated,
  onMasterUpdated,
  onProjectUpdated,
}) => {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [transformingClipId, setTransformingClipId] = useState<string | null>(null);
  const [transformingMasterId, setTransformingMasterId] = useState<string | null>(null);
  const [upgradingFullScreen, setUpgradingFullScreen] = useState(false);
  const [optimizingViral, setOptimizingViral] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const hasCroppedClips = project.clips.some((c) => c.framing_mode !== 'fit_blur');

  const handleOptimizeViral = async () => {
    setError(null);
    setOptimizingViral(true);
    try {
      const updated = await api.optimizeProjectViral(project.id);
      if (onProjectUpdated) {
        onProjectUpdated(updated);
      } else {
        updated.clips.forEach(onClipUpdated);
        updated.master_shorts.forEach(onMasterUpdated);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to apply 5 Viral Editing Rules.');
    } finally {
      setOptimizingViral(false);
    }
  };

  const handleMakeAllFullScreen = async () => {
    setError(null);
    setUpgradingFullScreen(true);
    try {
      const updated = await api.makeProjectFullScreen(project.id);
      if (onProjectUpdated) {
        onProjectUpdated(updated);
      } else {
        updated.clips.forEach(onClipUpdated);
        updated.master_shorts.forEach(onMasterUpdated);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to convert clips to Full Screen.');
    } finally {
      setUpgradingFullScreen(false);
    }
  };

  const copyText = (key: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 1600);
  };

  const handleOneClickCopyrightSafe = async (clip: ClipMetadata) => {
    setError(null);
    setTransformingClipId(clip.id);
    try {
      const updated = await api.autoMakeClipTransformative(project.id, clip.id, true);
      onClipUpdated(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to apply Copyright-Safe mode.');
    } finally {
      setTransformingClipId(null);
    }
  };

  const handleOneClickMasterCopyrightSafe = async (master: MasterShort) => {
    setError(null);
    setTransformingMasterId(master.id);
    try {
      const updated = await api.autoMakeMasterTransformative(project.id, master.id);
      onMasterUpdated(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to apply Copyright-Safe mode to Master Short.');
    } finally {
      setTransformingMasterId(null);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-white/10 bg-[#0e101b]/90 p-5">
        <div>
          <div className="flex items-center gap-2">
            <Sparkles className="h-5 w-5 text-violet-400" />
            <h2 className="text-xl font-bold text-white">{project.name}</h2>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            {project.clips.length} vertical 1080×1920 Shorts • Detected language:{' '}
            <span className="uppercase text-slate-200">{project.detected_language || project.language}</span>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={handleOptimizeViral}
            disabled={optimizingViral || upgradingFullScreen}
            title="Smart face close-up / 2-cam split, 2-3s intro hook, 5s micro-zoom, 3-word bold captions, clean audio + mild BGM"
            className="inline-flex items-center gap-2 rounded-xl border border-fuchsia-500/40 bg-fuchsia-500/15 px-4 py-2.5 text-sm font-semibold text-fuchsia-200 hover:bg-fuchsia-500/25 disabled:opacity-50 cursor-pointer"
          >
            {optimizingViral ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Wand2 className="h-4 w-4" />
            )}
            {optimizingViral ? 'Applying 5 Viral Rules...' : 'Auto-Edit (5 Viral Rules)'}
          </button>

          {hasCroppedClips && (
            <button
              type="button"
              onClick={handleMakeAllFullScreen}
              disabled={upgradingFullScreen || optimizingViral}
              className="inline-flex items-center gap-2 rounded-xl border border-amber-400/40 bg-amber-500/15 px-4 py-2.5 text-sm font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-50 cursor-pointer"
            >
              {upgradingFullScreen ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Maximize2 className="h-4 w-4" />
              )}
              {upgradingFullScreen ? 'Fixing Full Screen...' : 'All Full Screen'}
            </button>
          )}

          <a
            href={api.getDownloadAllUrl(project.id)}
            download
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-4 py-2.5 text-sm font-semibold text-white shadow-lg shadow-violet-600/25 hover:from-violet-500 hover:to-blue-500"
          >
            <Archive className="h-4 w-4" />
            Download All as ZIP
          </a>
        </div>
      </div>

      {/* Featured Master Shorts: Full Ready Compilation + AI Summary Short */}
      {project.master_shorts && project.master_shorts.length > 0 && (
        <section className="space-y-3">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-fuchsia-400" />
            <h3 className="text-base font-bold text-white">
              Featured Master Shorts (Full Compilation & AI Summary)
            </h3>
          </div>
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {project.master_shorts.map((master) => (
              <div
                key={master.id}
                className="flex flex-col sm:flex-row overflow-hidden rounded-2xl border border-fuchsia-500/30 bg-gradient-to-br from-violet-950/30 via-[#0e101b] to-blue-950/30 shadow-xl"
              >
                <div className="flex shrink-0 justify-center bg-black/70 p-3">
                  <div className="relative aspect-[9/16] w-[200px] overflow-hidden rounded-xl border border-white/15 bg-black">
                    <video
                      key={master.updated_at}
                      src={api.getMasterStreamUrl(project.id, master.id, master.updated_at)}
                      controls
                      controlsList="nodownload"
                      playsInline
                      preload="metadata"
                      className="h-full w-full object-contain"
                    />
                    {master.transformative?.enabled && (
                      <div className="pointer-events-none absolute left-2 bottom-12 flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-950/85 px-2 py-0.5 text-[10px] font-semibold text-emerald-300 backdrop-blur">
                        <ShieldCheck className="h-3 w-3" />
                        Copyright-Safe
                      </div>
                    )}
                    <div className="pointer-events-none absolute right-2 top-2 rounded-full bg-black/75 px-2 py-0.5 text-[11px] font-medium text-slate-200">
                      {master.duration.toFixed(0)}s
                    </div>
                  </div>
                </div>

                <div className="flex flex-1 flex-col justify-between p-4 space-y-3">
                  <div className="space-y-2">
                    <span
                      className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                        master.kind === 'full_ready_short'
                          ? 'border-violet-500/40 bg-violet-500/15 text-violet-200'
                          : 'border-blue-500/40 bg-blue-500/15 text-blue-200'
                      }`}
                    >
                      {master.badge}
                    </span>
                    <h4 className="text-base font-bold text-white leading-snug">{master.title}</h4>
                    <p className="text-xs text-slate-300 leading-relaxed">{master.description}</p>
                    {master.script_text && (
                      <div className="rounded-xl border border-white/10 bg-black/30 p-2.5 text-[11px] text-slate-400 max-h-24 overflow-y-auto">
                        <span className="font-semibold text-slate-300">Narration / Transcript: </span>
                        {master.script_text}
                      </div>
                    )}
                    <div className="flex flex-wrap gap-1.5 text-[11px] text-blue-300">
                      {master.hashtags.map((tag) => (
                        <span key={tag}>{tag.startsWith('#') ? tag : `#${tag}`}</span>
                      ))}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-3">
                    <button
                      type="button"
                      onClick={() => handleOneClickMasterCopyrightSafe(master)}
                      disabled={transformingMasterId === master.id}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/35 bg-emerald-500/15 px-3 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50 cursor-pointer"
                    >
                      {transformingMasterId === master.id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <ShieldCheck className="h-3.5 w-3.5" />
                      )}
                      {transformingMasterId === master.id
                        ? 'Applying Copyright-Safe...'
                        : master.transformative?.enabled
                        ? 'Re-apply Copyright-Safe'
                        : '1-Click Copyright-Safe'}
                    </button>
                    <a
                      href={api.getMasterDownloadUrl(project.id, master.id)}
                      download
                      className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-4 py-2 text-xs font-semibold text-white hover:from-violet-500 hover:to-blue-500"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Download
                    </a>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Individual Viral Clips Grid */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <div className="flex items-center gap-2">
          <Flame className="h-4 w-4 text-amber-400" />
          <h3 className="text-base font-bold text-white">
            Individual Viral Clips ({project.clips.length})
          </h3>
        </div>
        {error && <span className="text-xs text-rose-300">{error}</span>}
      </div>
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
        {project.clips.map((clip) => (
          <div
            key={clip.id}
            className="flex flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#0e101b]/90 shadow-xl transition hover:border-violet-500/40"
          >
            {/* 9:16 Vertical Video Preview */}
            <div className="relative flex justify-center bg-black/70 p-3">
              <div className="relative aspect-[9/16] w-full max-w-[260px] overflow-hidden rounded-xl border border-white/10 bg-black">
                <video
                  key={clip.updated_at}
                  src={api.getClipStreamUrl(project.id, clip.id, clip.updated_at)}
                  controls
                  controlsList="nodownload"
                  playsInline
                  preload="metadata"
                  className="h-full w-full object-contain"
                />
                <div className="pointer-events-none absolute left-2.5 top-2.5 flex items-center gap-1 rounded-full bg-black/75 px-2.5 py-1 text-xs font-bold text-amber-300 backdrop-blur">
                  <Flame className="h-3.5 w-3.5 text-amber-400" />
                  {clip.viral_score}
                </div>
                {clip.transformative?.enabled && (
                  <div className="pointer-events-none absolute left-2.5 bottom-12 flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-950/85 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-300 backdrop-blur">
                    <ShieldCheck className="h-3 w-3" />
                    Copyright-Safe
                  </div>
                )}
                <div className="pointer-events-none absolute right-2.5 top-2.5 rounded-full bg-black/75 px-2 py-0.5 text-[11px] font-medium text-slate-200 backdrop-blur">
                  {clip.duration.toFixed(0)}s
                </div>
              </div>
            </div>

            {/* Metadata & Actions */}
            <div className="flex flex-1 flex-col justify-between p-4 space-y-3">
              <div className="space-y-2.5">
                <div className="flex flex-wrap gap-1.5">
                  {clip.reason_tags.map((tag) => (
                    <span
                      key={tag}
                      className="rounded-md border border-violet-500/25 bg-violet-500/10 px-2 py-0.5 text-[10px] font-medium text-violet-300"
                    >
                      {tag}
                    </span>
                  ))}
                </div>

                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-bold text-white leading-snug">
                      #{clip.index} {clip.title}
                    </h3>
                    <button
                      type="button"
                      onClick={() => copyText(`title-${clip.id}`, clip.title)}
                      className="shrink-0 rounded p-1 text-slate-400 hover:bg-white/10 hover:text-white cursor-pointer"
                      title="Copy title"
                    >
                      {copiedKey === `title-${clip.id}` ? (
                        <Check className="h-3.5 w-3.5 text-emerald-400" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>
                  <p className="mt-1 text-xs text-slate-400 line-clamp-3">{clip.description}</p>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-blue-300">
                  <Hash className="h-3 w-3 text-blue-400" />
                  {clip.hashtags.map((tag) => (
                    <span key={tag}>{tag.startsWith('#') ? tag : `#${tag}`}</span>
                  ))}
                </div>

                {clip.keywords.length > 0 && (
                  <div className="flex flex-wrap gap-1 text-[10px] text-slate-400">
                    <span className="text-slate-500">Keywords:</span>
                    {clip.keywords.map((kw) => (
                      <span key={kw} className="rounded bg-white/5 px-1.5 py-0.5 text-slate-300">
                        {kw}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-2 border-t border-white/10 pt-3">
                <button
                  type="button"
                  onClick={() => handleOneClickCopyrightSafe(clip)}
                  disabled={transformingClipId === clip.id}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-emerald-500/35 bg-emerald-500/15 px-3 py-2 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50 cursor-pointer"
                >
                  {transformingClipId === clip.id ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ShieldCheck className="h-3.5 w-3.5" />
                  )}
                  {transformingClipId === clip.id
                    ? 'Adding AI Commentary & Free Music...'
                    : clip.transformative?.enabled
                    ? 'Re-apply 1-Click Copyright-Safe'
                    : '1-Click Make Copyright-Safe'}
                </button>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onEditClip(clip)}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-violet-500/35 bg-violet-500/15 px-3 py-2 text-xs font-semibold text-violet-200 hover:bg-violet-500/25 cursor-pointer"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" />
                    Edit & Captions
                  </button>
                  <a
                    href={api.getClipDownloadUrl(project.id, clip.id)}
                    download
                    className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-white/10 px-3 py-2 text-xs font-semibold text-white hover:bg-white/20"
                  >
                    <Download className="h-3.5 w-3.5" />
                    MP4
                  </a>
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
