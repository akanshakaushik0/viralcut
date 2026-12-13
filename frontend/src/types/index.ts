export type ProcessingStage =
  | 'queued'
  | 'extracting_audio'
  | 'transcribing'
  | 'analyzing_highlights'
  | 'generating_clips'
  | 'completed'
  | 'failed';

export type FramingMode = 'fit_blur' | 'split_stack' | 'auto' | 'center' | 'left' | 'right' | 'custom';
export type TransitionStyle = 'smooth_dissolve' | 'slide_up' | 'zoom_whip' | 'none';
export type MusicPreset = 'trending_lofi' | 'emotional_piano' | 'cinematic_focus' | 'custom' | 'none';
export type CaptionPosition = 'top' | 'middle' | 'bottom';

export interface WordTimestamp {
  word: string;
  start: number;
  end: number;
  is_keyword: boolean;
}

export interface TranscriptSegment {
  id: number;
  start: number;
  end: number;
  text: string;
  words: WordTimestamp[];
}

export interface CaptionStyle {
  font_family: string;
  font_size: number;
  primary_color: string;
  highlight_color: string;
  outline_color: string;
  position: CaptionPosition;
  uppercase: boolean;
  words_per_line: number;
}

export type TransformativeAudioMode = 'original' | 'commentary_mix' | 'royalty_free_replace';

export interface TransformativeSettings {
  enabled: boolean;
  audio_mode: TransformativeAudioMode;
  voice_source: 'ai' | 'recorded';
  voice_id: string;
  commentary_text: string;
  intro_hook_text: string;
  include_royalty_free_music: boolean;
  recorded_audio_filename: string;
}

export interface ClipMetadata {
  id: string;
  index: number;
  title: string;
  description: string;
  hashtags: string[];
  keywords: string[];
  viral_score: number;
  reason_tags: string[];
  hook_summary: string;
  start_time: number;
  end_time: number;
  duration: number;
  framing_mode: FramingMode;
  custom_focus_x: number;
  transition_style?: TransitionStyle;
  music_preset?: MusicPreset;
  music_volume?: number;
  custom_music_filename?: string;
  caption_style: CaptionStyle;
  subtitle_segments: TranscriptSegment[];
  transformative?: TransformativeSettings;
  video_filename: string;
  subtitle_filename: string;
  status: string;
  error_message?: string | null;
  updated_at: string;
}

export interface VideoInfo {
  filename: string;
  original_name: string;
  size_bytes: number;
  duration: number;
  width: number;
  height: number;
  fps: number;
  has_audio: boolean;
}

export interface MasterShort {
  id: string;
  kind: 'full_ready_short' | 'summary_short';
  badge: string;
  title: string;
  description: string;
  hashtags: string[];
  keywords: string[];
  script_text: string;
  duration: number;
  video_filename: string;
  subtitle_filename: string;
  subtitle_segments: TranscriptSegment[];
  caption_style: CaptionStyle;
  transformative?: TransformativeSettings;
  updated_at: string;
}

export interface StoryScene {
  id: string;
  index: number;
  scene_title: string;
  narration: string;
  visual_description: string;
  character_name: string;
  character_emotion: string;
  camera_motion: string;
  mood: string;
  environment?: string;
  pose?: string;
  duration: number;
  custom_image_filename: string;
  subtitle_segments: TranscriptSegment[];
}

export interface StoryProjectRecord {
  id: string;
  title: string;
  story_prompt: string;
  language: string;
  voice_id: string;
  aspect_ratio: '9:16' | '16:9';
  character_style: string;
  character_name: string;
  character_face_filename: string;
  include_bg_music: boolean;
  caption_style: CaptionStyle;
  status: string;
  progress: number;
  status_message: string;
  error_message?: string | null;
  description: string;
  hashtags: string[];
  keywords: string[];
  scenes: StoryScene[];
  video_filename: string;
  duration: number;
  created_at: string;
  updated_at: string;
}

export interface UpdateStoryPayload {
  title?: string;
  description?: string;
  hashtags?: string[];
  voice_id?: string;
  aspect_ratio?: '9:16' | '16:9';
  character_style?: string;
  character_name?: string;
  include_bg_music?: boolean;
  caption_style?: CaptionStyle;
  scenes?: StoryScene[];
}

export interface ProjectRecord {
  id: string;
  name: string;
  source_type: 'upload' | 'url';
  source_url?: string | null;
  language: string;
  detected_language?: string | null;
  target_clips: number;
  stage: ProcessingStage;
  progress: number;
  status_message: string;
  error_message?: string | null;
  video_info?: VideoInfo | null;
  transcript: TranscriptSegment[];
  full_transcript_text: string;
  clips: ClipMetadata[];
  master_shorts: MasterShort[];
  created_at: string;
  updated_at: string;
}

export interface DashboardStats {
  total_videos_processed: number;
  total_clips_generated: number;
  active_jobs: number;
  avg_viral_score: number;
  recent_projects: ProjectRecord[];
  processing_history: ProjectRecord[];
}

export interface SettingsStatus {
  ai_provider: string;
  gemini_configured: boolean;
  gemini_model: string;
  openai_configured: boolean;
  whisper_provider: string;
  whisper_model: string;
  youtube_api_configured: boolean;
  ffmpeg_available: boolean;
  ffmpeg_path: string;
  free_disk_mb: number;
  max_upload_size_mb: number;
  supported_languages: string[];
}

export interface EditClipPayload {
  title?: string;
  description?: string;
  hashtags?: string[];
  keywords?: string[];
  start_time?: number;
  end_time?: number;
  framing_mode?: FramingMode;
  custom_focus_x?: number;
  transition_style?: TransitionStyle;
  music_preset?: MusicPreset;
  music_volume?: number;
  caption_style?: CaptionStyle;
  subtitle_segments?: TranscriptSegment[];
  transformative?: TransformativeSettings;
}
