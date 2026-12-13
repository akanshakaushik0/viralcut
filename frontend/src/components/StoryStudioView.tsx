import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  Clapperboard,
  Download,
  Film,
  ImagePlus,
  Loader2,
  Music,
  RefreshCw,
  Sparkles,
  Trash2,
  UserCheck,
  Wand2,
} from 'lucide-react';
import { api } from '../api/client';
import type { StoryProjectRecord, StoryScene } from '../types';

const SAMPLE_STORIES = {
  hi: {
    title: 'Gaon Se AI Startup Ka Safar',
    prompt: `Scene 1: Ek chhote gaon ka ladka Aarav ek purane laptop par raat bhar coding aur AI seekhta hai.
Scene 2: Sab log use bolte hain ki bina bade shehar gaye kuch nahi hoga, par woh haar nahi maanta.
Scene 3: Woh kisanon ke liye ek Hindi AI voice assistant banata hai jo fasal ki bimari turant pehchaan leta hai.
Scene 4: Uska app poore desh me viral ho jata hai aur uska startup safal ho jata hai.`,
  },
  en: {
    title: 'The Midnight AI Builder',
    prompt: `Scene 1: Late at night in a quiet apartment, Maya stares at a failing prototype on her laptop screen.
Scene 2: Everyone told her a solo creator could never out-build a funded studio.
Scene 3: She combines smart automation with bold storytelling and ships a viral product in 48 hours.
Scene 4: By morning, thousands of creators are using her tool to launch their own channels.`,
  },
};

const EMOTIONS = ['focused', 'happy', 'surprised', 'determined', 'excited', 'serious'];
const MOTIONS = ['zoom_in', 'zoom_out', 'pan_left', 'pan_right'];
const MOODS = ['cyber_purple', 'warm_sunset', 'noir_dark', 'emerald_tech', 'golden_dawn'];
const ENVIRONMENTS = ['auto', 'night_desk', 'village_sunrise', 'city_skyline', 'stage_spotlight', 'tech_lab', 'stormy_road'];
const POSES = ['talking_gesture', 'typing_laptop', 'walking_forward', 'celebrating', 'thinking_chin', 'presenting_chart'];

export const StoryStudioView: React.FC = () => {
  const [stories, setStories] = useState<StoryProjectRecord[]>([]);
  const [activeStory, setActiveStory] = useState<StoryProjectRecord | null>(null);

  const [title, setTitle] = useState('');
  const [storyPrompt, setStoryPrompt] = useState(SAMPLE_STORIES.hi.prompt);
  const [language, setLanguage] = useState<'en' | 'hi'>('hi');
  const [voiceId, setVoiceId] = useState('hi-male');
  const [aspectRatio, setAspectRatio] = useState<'9:16' | '16:9'>('9:16');
  const [characterStyle, setCharacterStyle] = useState('3d_avatar');
  const [characterName, setCharacterName] = useState('Aarav');
  const [sceneCount, setSceneCount] = useState(5);
  const [includeBgMusic, setIncludeBgMusic] = useState(true);
  const [characterFaceFile, setCharacterFaceFile] = useState<File | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [savingEdits, setSavingEdits] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchStories = useCallback(async () => {
    try {
      const list = await api.listStories();
      setStories(list);
    } catch {
      // ignore transient error
    }
  }, []);

  useEffect(() => {
    fetchStories();
  }, [fetchStories]);

  // Poll active story while generating
  useEffect(() => {
    if (!activeStory) return;
    if (activeStory.status === 'completed' || activeStory.status === 'failed') return;

    const timer = setInterval(async () => {
      try {
        const latest = await api.getStory(activeStory.id);
        setActiveStory(latest);
        if (latest.status === 'completed' || latest.status === 'failed') {
          fetchStories();
        }
      } catch {
        // ignore transient poll errors
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [activeStory, fetchStories]);

  const handleLanguageChange = (lang: 'en' | 'hi') => {
    setLanguage(lang);
    setVoiceId(lang === 'hi' ? 'hi-male' : 'en-male');
  };

  const handleCreateStory = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (storyPrompt.trim().length < 10) {
      setError('Please write your story or scene outline (at least 10 characters).');
      return;
    }

    setSubmitting(true);
    try {
      const form = new FormData();
      form.append('title', title.trim());
      form.append('story_prompt', storyPrompt.trim());
      form.append('language', language);
      form.append('voice_id', voiceId);
      form.append('aspect_ratio', aspectRatio);
      form.append('character_style', characterStyle);
      form.append('character_name', characterName.trim() || 'Aarav');
      form.append('scene_count', String(sceneCount));
      form.append('include_bg_music', String(includeBgMusic));
      if (characterFaceFile) {
        form.append('character_face', characterFaceFile);
      }

      const created = await api.createStory(form);
      setActiveStory(created);
      fetchStories();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start story video generation.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSceneChange = (sceneId: string, patch: Partial<StoryScene>) => {
    setActiveStory((prev) =>
      prev
        ? {
            ...prev,
            scenes: prev.scenes.map((s) => (s.id === sceneId ? { ...s, ...patch } : s)),
          }
        : prev
    );
  };

  const handleSceneImageUpload = async (sceneId: string, file: File | undefined) => {
    if (!activeStory || !file) return;
    try {
      const updated = await api.uploadSceneImage(activeStory.id, sceneId, file);
      setActiveStory(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to upload scene image.');
    }
  };

  const handleRegenerateStory = async () => {
    if (!activeStory) return;
    setSavingEdits(true);
    setError(null);
    try {
      const updated = await api.updateAndRerenderStory(activeStory.id, {
        title: activeStory.title,
        voice_id: activeStory.voice_id,
        aspect_ratio: activeStory.aspect_ratio,
        character_style: activeStory.character_style,
        character_name: activeStory.character_name,
        include_bg_music: activeStory.include_bg_music,
        scenes: activeStory.scenes,
      });
      setActiveStory(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to regenerate story video.');
    } finally {
      setSavingEdits(false);
    }
  };

  const handleDeleteStory = async (storyId: string) => {
    await api.deleteStory(storyId);
    if (activeStory?.id === storyId) setActiveStory(null);
    fetchStories();
  };

  return (
    <div className="space-y-6">
      {/* Studio Header */}
      <div className="rounded-2xl border border-white/10 bg-gradient-to-r from-violet-950/40 via-[#0e101b] to-blue-950/40 p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-violet-500/35 bg-violet-500/15 px-3 py-1 text-xs font-semibold text-violet-200">
              <Clapperboard className="h-3.5 w-3.5" />
              AI Story Video Generator
            </span>
            <h2 className="mt-2 text-2xl font-bold text-white">
              Story & Scene-to-Video Studio
            </h2>
            <p className="mt-1 text-sm text-slate-400">
              Apni story ya scene-by-scene script likhein — AI khud scenes direct karega, talking animated face character, neural voiceover, camera motion, music aur animated captions ke saath full video (9:16 Shorts ya 16:9 Full Video) render karega.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => {
                handleLanguageChange('hi');
                setTitle(SAMPLE_STORIES.hi.title);
                setStoryPrompt(SAMPLE_STORIES.hi.prompt);
              }}
              className="rounded-xl border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/10 cursor-pointer"
            >
              Load Hindi Story Example
            </button>
            <button
              type="button"
              onClick={() => {
                handleLanguageChange('en');
                setTitle(SAMPLE_STORIES.en.title);
                setStoryPrompt(SAMPLE_STORIES.en.prompt);
              }}
              className="rounded-xl border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/10 cursor-pointer"
            >
              Load English Story Example
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3.5 text-xs text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Story Creation Form */}
        <form
          onSubmit={handleCreateStory}
          className="lg:col-span-5 space-y-4 rounded-2xl border border-white/10 bg-[#0e101b]/90 p-5"
        >
          <h3 className="flex items-center gap-2 text-base font-semibold text-white">
            <Wand2 className="h-4 w-4 text-violet-400" />
            1. Write Your Story or Scenes
          </h3>

          <div>
            <label className="mb-1 block text-xs text-slate-400">Video Title (optional)</label>
            <input
              type="text"
              placeholder="e.g., Gaon Se AI Startup Ka Safar"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2 text-sm text-white"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs text-slate-400">
              Story Prompt or Scene-by-Scene Script
            </label>
            <textarea
              rows={6}
              value={storyPrompt}
              onChange={(e) => setStoryPrompt(e.target.value)}
              placeholder="Write your full story or list Scene 1, Scene 2, Scene 3..."
              className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3.5 py-2.5 text-sm text-white focus:border-violet-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs text-slate-400">Language</label>
              <select
                value={language}
                onChange={(e) => handleLanguageChange(e.target.value as 'en' | 'hi')}
                className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
              >
                <option value="hi">Hindi (हिन्दी)</option>
                <option value="en">English</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs text-slate-400">Voiceover Artist</label>
              <select
                value={voiceId}
                onChange={(e) => setVoiceId(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
              >
                <option value="hi-male">Madhur (Hindi Male)</option>
                <option value="hi-female">Swara (Hindi Female)</option>
                <option value="en-male">Andrew (English Male)</option>
                <option value="en-female">Aria (English Female)</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs text-slate-400">Video Format</label>
              <select
                value={aspectRatio}
                onChange={(e) => setAspectRatio(e.target.value as '9:16' | '16:9')}
                className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
              >
                <option value="9:16">9:16 Vertical Shorts (1080×1920)</option>
                <option value="16:9">16:9 Full Widescreen (1920×1080)</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs text-slate-400">Scenes Count</label>
              <select
                value={sceneCount}
                onChange={(e) => setSceneCount(Number(e.target.value))}
                className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
              >
                {[3, 4, 5, 6, 7, 8, 9, 10].map((n) => (
                  <option key={n} value={n}>
                    {n} Scenes
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs text-slate-400">Character Name</label>
              <input
                type="text"
                value={characterName}
                onChange={(e) => setCharacterName(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Character Style</label>
              <select
                value={characterStyle}
                onChange={(e) => setCharacterStyle(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
              >
                <option value="3d_avatar">3D Animated Creator</option>
                <option value="anime_hero">Anime Hero</option>
                <option value="cyber_creator">Cyberpunk Creator</option>
                <option value="minimal_narrator">Minimal Narrator</option>
              </select>
            </div>
          </div>

          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3 space-y-2">
            <label className="flex items-center gap-2 text-xs font-medium text-slate-300">
              <UserCheck className="h-4 w-4 text-blue-400" />
              Optional: Upload Custom Character Face (PNG/JPG)
            </label>
            <input
              type="file"
              accept=".png,.jpg,.jpeg,.webp"
              onChange={(e) => setCharacterFaceFile(e.target.files?.[0] || null)}
              className="block w-full text-xs text-slate-400 file:mr-3 file:rounded-lg file:border-0 file:bg-violet-600/25 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-violet-200 cursor-pointer"
            />
          </div>

          <label className="flex items-center justify-between rounded-xl border border-white/10 bg-white/[0.02] px-3.5 py-2.5 text-xs text-slate-300 cursor-pointer">
            <span className="flex items-center gap-2">
              <Music className="h-4 w-4 text-fuchsia-400" />
              Include Ambient Background Music
            </span>
            <input
              type="checkbox"
              checked={includeBgMusic}
              onChange={(e) => setIncludeBgMusic(e.target.checked)}
              className="h-4 w-4 accent-violet-500"
            />
          </label>

          <button
            type="submit"
            disabled={submitting}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-violet-600/25 hover:from-violet-500 hover:to-blue-500 disabled:opacity-50 cursor-pointer"
          >
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {submitting ? 'Starting Story Pipeline...' : 'Generate Animated Story Video'}
          </button>
        </form>

        {/* Right: Active Story Output + Editable Storyboard */}
        <div className="lg:col-span-7 space-y-5">
          {!activeStory ? (
            <div className="flex h-full min-h-[380px] flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 bg-[#0e101b]/50 p-10 text-center">
              <Film className="mb-3 h-10 w-10 text-slate-500" />
              <p className="text-sm font-semibold text-slate-300">
                Your Generated Story Video & Scene Editor will appear here
              </p>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                Enter a story prompt or scene list on the left and click Generate Animated Story Video, or open a saved story below.
              </p>
            </div>
          ) : (
            <div className="space-y-5 rounded-2xl border border-white/10 bg-[#0e101b]/90 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-lg font-bold text-white">{activeStory.title}</h3>
                  <p className="text-xs text-slate-400">
                    {activeStory.aspect_ratio} • {activeStory.scenes.length} scenes •{' '}
                    {activeStory.duration ? `${activeStory.duration.toFixed(1)}s` : activeStory.status}
                  </p>
                </div>

                {activeStory.status === 'completed' && activeStory.video_filename && (
                  <a
                    href={api.getStoryDownloadUrl(activeStory.id)}
                    download
                    className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-4 py-2 text-xs font-semibold text-white"
                  >
                    <Download className="h-4 w-4" />
                    Download Story MP4
                  </a>
                )}
              </div>

              {activeStory.status !== 'completed' && (
                <div className="space-y-2 rounded-xl border border-white/10 bg-white/[0.02] p-4">
                  <div className="flex justify-between text-xs text-slate-300">
                    <span>{activeStory.status_message}</span>
                    <span>{activeStory.progress}%</span>
                  </div>
                  <div className="h-2.5 w-full overflow-hidden rounded-full bg-white/10">
                    <div
                      className={`h-full rounded-full transition-all ${
                        activeStory.status === 'failed'
                          ? 'bg-rose-500'
                          : 'bg-gradient-to-r from-violet-500 to-blue-500'
                      }`}
                      style={{ width: `${Math.max(5, activeStory.progress)}%` }}
                    />
                  </div>
                  {activeStory.error_message && (
                    <p className="text-xs text-rose-300">{activeStory.error_message}</p>
                  )}
                </div>
              )}

              {activeStory.status === 'completed' && activeStory.video_filename && (
                <div className="flex justify-center rounded-xl bg-black/75 p-4">
                  <video
                    key={activeStory.updated_at}
                    src={api.getStoryStreamUrl(activeStory.id, activeStory.updated_at)}
                    controls
                    playsInline
                    className={
                      activeStory.aspect_ratio === '9:16'
                        ? 'aspect-[9/16] max-h-[460px] rounded-xl border border-white/15'
                        : 'aspect-video w-full rounded-xl border border-white/15'
                    }
                  />
                </div>
              )}

              {/* Storyboard Scenes Editor */}
              {activeStory.scenes.length > 0 && (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="text-sm font-semibold text-white">
                      Editable Storyboard Scenes ({activeStory.scenes.length})
                    </h4>
                    <button
                      type="button"
                      onClick={handleRegenerateStory}
                      disabled={savingEdits || (activeStory.status !== 'completed' && activeStory.status !== 'failed')}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-violet-500/40 bg-violet-500/15 px-3.5 py-1.5 text-xs font-semibold text-violet-200 hover:bg-violet-500/25 disabled:opacity-45 cursor-pointer"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      {savingEdits ? 'Re-rendering...' : 'Regenerate Story Video'}
                    </button>
                  </div>

                  <div className="max-h-[420px] space-y-3 overflow-y-auto pr-1">
                    {activeStory.scenes.map((scene) => (
                      <div
                        key={scene.id}
                        className="rounded-xl border border-white/10 bg-white/[0.02] p-3.5 space-y-2.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-bold text-violet-300">
                            Scene #{scene.index}: {scene.scene_title}
                          </span>
                          <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-white/10 cursor-pointer">
                            <ImagePlus className="h-3.5 w-3.5 text-blue-400" />
                            {scene.custom_image_filename ? 'Custom BG Set' : 'Upload Scene BG'}
                            <input
                              type="file"
                              accept=".png,.jpg,.jpeg,.webp"
                              className="hidden"
                              onChange={(e) => handleSceneImageUpload(scene.id, e.target.files?.[0])}
                            />
                          </label>
                        </div>

                        <textarea
                          rows={2}
                          value={scene.narration}
                          onChange={(e) => handleSceneChange(scene.id, { narration: e.target.value })}
                          className="w-full rounded-lg border border-white/10 bg-[#07080d] px-3 py-2 text-xs text-white"
                        />

                        <div className="grid grid-cols-3 gap-2">
                          <select
                            value={scene.character_emotion}
                            onChange={(e) =>
                              handleSceneChange(scene.id, { character_emotion: e.target.value })
                            }
                            className="rounded-lg border border-white/10 bg-[#07080d] px-2 py-1.5 text-[11px] text-slate-200"
                          >
                            {EMOTIONS.map((em) => (
                              <option key={em} value={em}>
                                Emotion: {em}
                              </option>
                            ))}
                          </select>
                          <select
                            value={scene.camera_motion}
                            onChange={(e) =>
                              handleSceneChange(scene.id, { camera_motion: e.target.value })
                            }
                            className="rounded-lg border border-white/10 bg-[#07080d] px-2 py-1.5 text-[11px] text-slate-200"
                          >
                            {MOTIONS.map((m) => (
                              <option key={m} value={m}>
                                Camera: {m}
                              </option>
                            ))}
                          </select>
                          <select
                            value={scene.mood}
                            onChange={(e) => handleSceneChange(scene.id, { mood: e.target.value })}
                            className="rounded-lg border border-white/10 bg-[#07080d] px-2 py-1.5 text-[11px] text-slate-200"
                          >
                            {MOODS.map((md) => (
                              <option key={md} value={md}>
                                Mood: {md}
                              </option>
                            ))}
                          </select>
                          <select
                            value={scene.environment || 'auto'}
                            onChange={(e) => handleSceneChange(scene.id, { environment: e.target.value })}
                            className="rounded-lg border border-white/10 bg-[#07080d] px-2 py-1.5 text-[11px] text-slate-200"
                          >
                            {ENVIRONMENTS.map((env) => (
                              <option key={env} value={env}>
                                Scene: {env}
                              </option>
                            ))}
                          </select>
                          <select
                            value={scene.pose || 'talking_gesture'}
                            onChange={(e) => handleSceneChange(scene.id, { pose: e.target.value })}
                            className="rounded-lg border border-white/10 bg-[#07080d] px-2 py-1.5 text-[11px] text-slate-200"
                          >
                            {POSES.map((p) => (
                              <option key={p} value={p}>
                                Action: {p}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Saved Story Projects */}
      {stories.length > 0 && (
        <section className="rounded-2xl border border-white/10 bg-[#0e101b]/80 p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">Saved Story Videos</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {stories.map((st) => (
              <div
                key={st.id}
                className="flex items-center justify-between rounded-xl border border-white/10 bg-white/[0.02] p-3.5"
              >
                <div className="min-w-0 pr-2">
                  <p className="truncate text-sm font-semibold text-white">{st.title}</p>
                  <p className="text-[11px] text-slate-400">
                    {st.aspect_ratio} • {st.scenes.length} scenes • {st.status}
                  </p>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setActiveStory(st)}
                    className="rounded-lg bg-violet-600/20 px-2.5 py-1 text-xs font-medium text-violet-200 hover:bg-violet-600/35 cursor-pointer"
                  >
                    Open
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeleteStory(st.id)}
                    className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300 cursor-pointer"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};
