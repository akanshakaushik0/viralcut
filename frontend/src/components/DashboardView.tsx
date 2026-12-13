import React, { useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Clock,
  Film,
  Flame,
  FolderOpen,
  Loader2,
  PlayCircle,
  RefreshCw,
  Scissors,
  Trash2,
  Video,
} from 'lucide-react';
import type { DashboardStats, ProjectRecord } from '../types';
import { UploadPanel } from './UploadPanel';

interface DashboardViewProps {
  stats: DashboardStats | null;
  loading: boolean;
  maxUploadSizeMb: number;
  onProjectCreated: (project: ProjectRecord) => void;
  onOpenProject: (project: ProjectRecord) => void;
  onDeleteProject: (projectId: string) => Promise<void>;
  onDeleteAllProjects: () => Promise<void>;
  onRefresh: () => void;
}

function stageBadge(stage: ProjectRecord['stage']) {
  switch (stage) {
    case 'completed':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
    case 'failed':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/30';
    default:
      return 'bg-violet-500/15 text-violet-300 border-violet-500/30';
  }
}

function formatDuration(sec?: number): string {
  if (!sec) return '—';
  const mins = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return `${mins}m ${rem}s`;
}

export const DashboardView: React.FC<DashboardViewProps> = ({
  stats,
  loading,
  maxUploadSizeMb,
  onProjectCreated,
  onOpenProject,
  onDeleteProject,
  onDeleteAllProjects,
  onRefresh,
}) => {
  const [confirmTarget, setConfirmTarget] = useState<ProjectRecord | 'ALL' | null>(null);
  const [deleting, setDeleting] = useState(false);

  const handleConfirmDelete = async () => {
    if (!confirmTarget) return;
    setDeleting(true);
    try {
      if (confirmTarget === 'ALL') {
        await onDeleteAllProjects();
      } else {
        await onDeleteProject(confirmTarget.id);
      }
      setConfirmTarget(null);
    } finally {
      setDeleting(false);
    }
  };
  const cards = [
    {
      label: 'Total Videos Processed',
      value: stats?.total_videos_processed ?? 0,
      icon: Video,
      accent: 'from-violet-500/20 to-violet-500/5 text-violet-300 border-violet-500/25',
    },
    {
      label: 'Total Clips Generated',
      value: stats?.total_clips_generated ?? 0,
      icon: Scissors,
      accent: 'from-blue-500/20 to-blue-500/5 text-blue-300 border-blue-500/25',
    },
    {
      label: 'Active AI Jobs',
      value: stats?.active_jobs ?? 0,
      icon: Activity,
      accent: 'from-fuchsia-500/20 to-fuchsia-500/5 text-fuchsia-300 border-fuchsia-500/25',
    },
    {
      label: 'Avg Viral Score',
      value: stats?.avg_viral_score ? `${stats.avg_viral_score}/100` : '—',
      icon: Flame,
      accent: 'from-amber-500/20 to-amber-500/5 text-amber-300 border-amber-500/25',
    },
  ];

  return (
    <div className="space-y-6">
      {/* KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {cards.map((card) => {
          const Icon = card.icon;
          return (
            <div
              key={card.label}
              className="rounded-2xl border border-white/10 bg-[#0e101b]/80 p-4 backdrop-blur-xl transition hover:border-white/20"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                  {card.label}
                </span>
                <div
                  className={`flex h-9 w-9 items-center justify-center rounded-xl border bg-gradient-to-br ${card.accent}`}
                >
                  <Icon className="h-4 w-4" />
                </div>
              </div>
              <div className="mt-3 text-2xl font-bold text-white">
                {loading && !stats ? '…' : card.value}
              </div>
            </div>
          );
        })}
      </div>

      {/* Upload & URL Import */}
      <UploadPanel maxUploadSizeMb={maxUploadSizeMb} onProjectCreated={onProjectCreated} />

      {/* Recent Projects Grid */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-base font-semibold text-white">
            <Film className="h-4 w-4 text-violet-400" />
            Recent Projects
          </h3>
          <div className="flex items-center gap-2">
            {!!stats?.recent_projects?.length && (
              <button
                type="button"
                onClick={() => setConfirmTarget('ALL')}
                className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20 cursor-pointer"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Delete All
              </button>
            )}
            <button
              type="button"
              onClick={onRefresh}
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-white/10 cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
          </div>
        </div>

        {!stats?.recent_projects?.length ? (
          <div className="rounded-2xl border border-dashed border-white/10 bg-[#0e101b]/50 p-10 text-center">
            <FolderOpen className="mx-auto mb-3 h-9 w-9 text-slate-500" />
            <p className="text-sm font-medium text-slate-300">No projects yet</p>
            <p className="mt-1 text-xs text-slate-500">
              Upload a long-form video above to generate your first batch of 9:16 YouTube Shorts.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {stats.recent_projects.map((proj) => (
              <div
                key={proj.id}
                className="group flex flex-col justify-between rounded-2xl border border-white/10 bg-[#0e101b]/80 p-4 transition hover:border-violet-500/40"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h4 className="line-clamp-1 font-semibold text-white">{proj.name}</h4>
                    <span
                      className={`shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-medium capitalize ${stageBadge(
                        proj.stage
                      )}`}
                    >
                      {proj.stage.replace('_', ' ')}
                    </span>
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-xs text-slate-400">
                    {proj.error_message || proj.status_message}
                  </p>
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-white/5 pt-3 text-xs text-slate-400">
                  <div className="flex items-center gap-3">
                    <span>{formatDuration(proj.video_info?.duration)}</span>
                    <span>•</span>
                    <span className="text-violet-300 font-medium">{proj.clips.length} clips</span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => onOpenProject(proj)}
                      className="inline-flex items-center gap-1 rounded-lg bg-violet-600/20 px-2.5 py-1 text-xs font-medium text-violet-200 hover:bg-violet-600/35 cursor-pointer"
                    >
                      <PlayCircle className="h-3.5 w-3.5" />
                      Open
                    </button>
                    <button
                      type="button"
                      aria-label={`Delete ${proj.name}`}
                      onClick={() => setConfirmTarget(proj)}
                      className="inline-flex items-center gap-1 rounded-lg border border-rose-500/25 bg-rose-500/10 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/25 cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Delete
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Processing History Table */}
      {!!stats?.processing_history?.length && (
        <section className="rounded-2xl border border-white/10 bg-[#0e101b]/80 p-5">
          <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-white">
            <Clock className="h-4 w-4 text-blue-400" />
            Processing History
          </h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-white/10 text-slate-400">
                  <th className="py-2.5 pr-4 font-medium">Project</th>
                  <th className="py-2.5 pr-4 font-medium">Source</th>
                  <th className="py-2.5 pr-4 font-medium">Duration</th>
                  <th className="py-2.5 pr-4 font-medium">Clips</th>
                  <th className="py-2.5 pr-4 font-medium">Status</th>
                  <th className="py-2.5 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {stats.processing_history.map((item) => (
                  <tr key={item.id} className="hover:bg-white/[0.02]">
                    <td className="py-2.5 pr-4 font-medium text-slate-200">{item.name}</td>
                    <td className="py-2.5 pr-4 capitalize text-slate-400">{item.source_type}</td>
                    <td className="py-2.5 pr-4 text-slate-400">
                      {formatDuration(item.video_info?.duration)}
                    </td>
                    <td className="py-2.5 pr-4 text-slate-300">{item.clips.length}</td>
                    <td className="py-2.5 pr-4">
                      <span
                        className={`inline-block rounded-full border px-2 py-0.5 text-[11px] capitalize ${stageBadge(
                          item.stage
                        )}`}
                      >
                        {item.stage.replace('_', ' ')} ({item.progress}%)
                      </span>
                    </td>
                    <td className="py-2.5 text-right">
                      <div className="inline-flex items-center gap-3">
                        <button
                          type="button"
                          onClick={() => onOpenProject(item)}
                          className="text-violet-400 hover:text-violet-300 font-medium cursor-pointer"
                        >
                          View
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmTarget(item)}
                          className="inline-flex items-center gap-1 text-rose-400 hover:text-rose-300 font-medium cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" />
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Delete Confirmation Modal */}
      {confirmTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-2xl border border-rose-500/30 bg-[#0e101b] p-6 shadow-2xl space-y-4">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-rose-500/15 text-rose-400">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div>
                <h4 className="text-base font-bold text-white">
                  {confirmTarget === 'ALL'
                    ? 'Delete All Projects & Clips?'
                    : `Delete "${confirmTarget.name}"?`}
                </h4>
                <p className="mt-1 text-xs leading-relaxed text-slate-400">
                  {confirmTarget === 'ALL'
                    ? 'This will permanently delete all projects, uploaded videos, generated clips, master shorts, subtitles, and audio files from disk.'
                    : `This will permanently delete this project along with its ${confirmTarget.clips.length} clips, ${confirmTarget.master_shorts?.length || 0} master shorts, source video, and subtitles.`}
                </p>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2.5 pt-2">
              <button
                type="button"
                disabled={deleting}
                onClick={() => setConfirmTarget(null)}
                className="rounded-xl border border-white/15 bg-white/5 px-4 py-2 text-xs font-semibold text-slate-200 hover:bg-white/10 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={handleConfirmDelete}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-500 disabled:opacity-50 cursor-pointer"
              >
                {deleting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                {deleting ? 'Deleting...' : confirmTarget === 'ALL' ? 'Delete Everything' : 'Delete Project & Clips'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
