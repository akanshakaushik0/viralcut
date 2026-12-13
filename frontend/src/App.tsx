import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  Clapperboard,
  Film,
  LayoutDashboard,
  Menu,
  Scissors,
  Settings,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from './api/client';
import { ClipPreviewView } from './components/ClipPreviewView';
import { DashboardView } from './components/DashboardView';
import { ProcessingView } from './components/ProcessingView';
import { SettingsView } from './components/SettingsView';
import { StoryStudioView } from './components/StoryStudioView';
import { VideoEditorView } from './components/VideoEditorView';
import type { ClipMetadata, DashboardStats, MasterShort, ProjectRecord, SettingsStatus } from './types';

type PageView = 'dashboard' | 'processing' | 'clips' | 'editor' | 'story' | 'settings';

export function App() {
  const [view, setView] = useState<PageView>('dashboard');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [dashboard, setDashboard] = useState<DashboardStats | null>(null);
  const [settings, setSettings] = useState<SettingsStatus | null>(null);
  const [loadingDashboard, setLoadingDashboard] = useState(true);

  const [activeProject, setActiveProject] = useState<ProjectRecord | null>(null);
  const [activeClip, setActiveClip] = useState<ClipMetadata | null>(null);

  const loadDashboardAndSettings = useCallback(async () => {
    setLoadingDashboard(true);
    try {
      const [dash, cfg] = await Promise.all([api.getDashboard(), api.getSettings()]);
      setDashboard(dash);
      setSettings(cfg);
    } catch {
      // Backend might still be starting up
    } finally {
      setLoadingDashboard(false);
    }
  }, []);

  useEffect(() => {
    loadDashboardAndSettings();
  }, [loadDashboardAndSettings]);

  // Poll active processing project until completed or failed
  useEffect(() => {
    if (!activeProject) return;
    const isRunning =
      activeProject.stage !== 'completed' && activeProject.stage !== 'failed';
    if (!isRunning) return;

    const timer = setInterval(async () => {
      try {
        const latest = await api.getProject(activeProject.id);
        setActiveProject(latest);
        if (latest.stage === 'completed') {
          loadDashboardAndSettings();
        } else if (latest.stage === 'failed') {
          loadDashboardAndSettings();
        }
      } catch {
        // ignore transient poll errors
      }
    }, 2000);

    return () => clearInterval(timer);
  }, [activeProject, loadDashboardAndSettings]);

  const handleProjectCreated = (project: ProjectRecord) => {
    setActiveProject(project);
    setActiveClip(null);
    setView('processing');
    loadDashboardAndSettings();
  };

  const handleOpenProject = async (project: ProjectRecord) => {
    try {
      const fresh = await api.getProject(project.id);
      setActiveProject(fresh);
      setActiveClip(null);
      if (fresh.stage === 'completed' && fresh.clips.length > 0) {
        setView('clips');
      } else {
        setView('processing');
      }
    } catch {
      setActiveProject(project);
      setView(project.stage === 'completed' ? 'clips' : 'processing');
    }
  };

  const handleDeleteProject = async (projectId: string) => {
    await api.deleteProject(projectId);
    if (activeProject?.id === projectId) {
      setActiveProject(null);
      setActiveClip(null);
      setView('dashboard');
    }
    loadDashboardAndSettings();
  };

  const handleDeleteAllProjects = async () => {
    await api.deleteAllProjects();
    setActiveProject(null);
    setActiveClip(null);
    setView('dashboard');
    loadDashboardAndSettings();
  };

  const handleRetryProject = async () => {
    if (!activeProject) return;
    const updated = await api.reprocessProject(activeProject.id);
    setActiveProject(updated);
    setView('processing');
  };

  const handleClipUpdated = (updated: ClipMetadata) => {
    setActiveClip(updated);
    setActiveProject((prev) =>
      prev
        ? {
            ...prev,
            clips: prev.clips.map((c) => (c.id === updated.id ? updated : c)),
          }
        : prev
    );
  };

  const handleMasterUpdated = (updated: MasterShort) => {
    setActiveProject((prev) =>
      prev
        ? {
            ...prev,
            master_shorts: prev.master_shorts.map((m) => (m.id === updated.id ? updated : m)),
          }
        : prev
    );
  };

  const navItems: {
    id: PageView;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
    disabled?: boolean;
  }[] = [
    { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
    { id: 'story', label: 'Story Studio', icon: Clapperboard },
    {
      id: 'processing',
      label: 'Processing',
      icon: Activity,
      disabled: !activeProject,
    },
    {
      id: 'clips',
      label: 'Clip Preview',
      icon: Film,
      disabled: !activeProject || activeProject.clips.length === 0,
    },
    {
      id: 'editor',
      label: 'Video Editor',
      icon: Scissors,
      disabled: !activeProject || !activeClip,
    },
    { id: 'settings', label: 'Settings', icon: Settings },
  ];

  return (
    <div className="min-h-screen bg-[#07080d] text-slate-100">
      {/* Subtle Ambient Background Glow */}
      <div className="pointer-events-none fixed inset-0 overflow-hidden">
        <div className="animate-pulse-glow absolute -left-32 -top-32 h-96 w-96 rounded-full bg-violet-600/15 blur-[120px]" />
        <div className="animate-pulse-glow absolute -right-32 top-1/3 h-96 w-96 rounded-full bg-blue-600/15 blur-[120px]" />
      </div>

      {/* Top Navigation */}
      <header className="sticky top-0 z-30 border-b border-white/10 bg-[#07080d]/85 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-3 sm:px-6">
          <button
            type="button"
            onClick={() => setView('dashboard')}
            className="flex items-center gap-2.5 text-left cursor-pointer"
          >
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-violet-600 to-blue-600 shadow-lg shadow-violet-600/30">
              <Sparkles className="h-5 w-5 text-white" />
            </div>
            <div>
              <span className="text-base font-extrabold tracking-tight text-white">
                ViralCut <span className="bg-gradient-to-r from-violet-400 to-blue-400 bg-clip-text text-transparent">AI</span>
              </span>
              <p className="text-[10px] text-slate-400">YouTube Shorts Studio</p>
            </div>
          </button>

          {/* Desktop Nav */}
          <nav className="hidden md:flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/[0.03] p-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = view === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  disabled={item.disabled}
                  onClick={() => setView(item.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    active
                      ? 'bg-gradient-to-r from-violet-600/90 to-blue-600/90 text-white shadow'
                      : 'text-slate-400 hover:text-white'
                  } disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {item.label}
                </button>
              );
            })}
          </nav>

          {/* Status Pill + Mobile Menu */}
          <div className="flex items-center gap-2">
            {settings && (
              <button
                type="button"
                onClick={() => setView('settings')}
                className={`hidden sm:inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium cursor-pointer ${
                  settings.gemini_configured
                    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                    : 'border-amber-500/30 bg-amber-500/10 text-amber-300'
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    settings.gemini_configured ? 'bg-emerald-400' : 'bg-amber-400'
                  }`}
                />
                {settings.gemini_configured ? 'Gemini Ready' : 'Configure API Key'}
              </button>
            )}

            <button
              type="button"
              onClick={() => setMobileMenuOpen((v) => !v)}
              className="rounded-lg border border-white/10 p-2 text-slate-300 md:hidden"
              aria-label="Toggle Menu"
            >
              {mobileMenuOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {/* Mobile Nav Drawer */}
        {mobileMenuOpen && (
          <div className="border-t border-white/10 bg-[#0b0d16] px-4 py-3 md:hidden space-y-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  type="button"
                  disabled={item.disabled}
                  onClick={() => {
                    setView(item.id);
                    setMobileMenuOpen(false);
                  }}
                  className={`flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold ${
                    view === item.id
                      ? 'bg-violet-600/25 text-violet-200'
                      : 'text-slate-300 hover:bg-white/5'
                  } disabled:opacity-35`}
                >
                  <Icon className="h-4 w-4" />
                  {item.label}
                </button>
              );
            })}
          </div>
        )}
      </header>

      {/* Main Content */}
      <main className="relative z-10 mx-auto max-w-7xl px-4 py-6 sm:px-6 sm:py-8">
        {view === 'dashboard' && (
          <DashboardView
            stats={dashboard}
            loading={loadingDashboard}
            maxUploadSizeMb={settings?.max_upload_size_mb ?? 30720}
            onProjectCreated={handleProjectCreated}
            onOpenProject={handleOpenProject}
            onDeleteProject={handleDeleteProject}
            onDeleteAllProjects={handleDeleteAllProjects}
            onRefresh={loadDashboardAndSettings}
          />
        )}

        {view === 'story' && <StoryStudioView />}

        {view === 'processing' && activeProject && (
          <ProcessingView
            project={activeProject}
            onRetry={handleRetryProject}
            onViewClips={() => setView('clips')}
            onGoSettings={() => setView('settings')}
          />
        )}

        {view === 'clips' && activeProject && (
          <ClipPreviewView
            project={activeProject}
            onEditClip={(clip) => {
              setActiveClip(clip);
              setView('editor');
            }}
            onClipUpdated={handleClipUpdated}
            onMasterUpdated={handleMasterUpdated}
            onProjectUpdated={(updated) => setActiveProject(updated)}
          />
        )}

        {view === 'editor' && activeProject && activeClip && (
          <VideoEditorView
            project={activeProject}
            clip={activeClip}
            onClipUpdated={handleClipUpdated}
            onBack={() => setView('clips')}
          />
        )}

        {view === 'settings' && (
          <SettingsView settings={settings} onRefresh={loadDashboardAndSettings} />
        )}
      </main>
    </div>
  );
}

export default App;
