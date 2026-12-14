import type {
  ClipMetadata,
  DashboardStats,
  EditClipPayload,
  MasterShort,
  ProjectRecord,
  SettingsStatus,
  StoryProjectRecord,
  UpdateStoryPayload,
} from '../types';

const API_BASE = '/api';

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `Request failed with status ${res.status}`;
    try {
      const body = await res.json();
      message = body.message || body.detail || message;
    } catch {
      // ignore non-json error body
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  async getDashboard(): Promise<DashboardStats> {
    const res = await fetch(`${API_BASE}/dashboard`);
    return handleResponse<DashboardStats>(res);
  },

  async getProject(projectId: string): Promise<ProjectRecord> {
    const res = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}`);
    return handleResponse<ProjectRecord>(res);
  },

  async deleteProject(projectId: string): Promise<void> {
    const res = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}`, {
      method: 'DELETE',
    });
    await handleResponse(res);
  },

  async deleteAllProjects(): Promise<void> {
    const res = await fetch(`${API_BASE}/projects`, {
      method: 'DELETE',
    });
    await handleResponse(res);
  },

  uploadVideoWithProgress(
    file: File,
    options: {
      projectName?: string;
      language: string;
      targetClips: number;
      autoCopyrightSafe?: boolean;
      audioFile?: File | null;
    },
    onProgress: (percent: number) => void
  ): Promise<ProjectRecord> {
    return new Promise((resolve, reject) => {
      const formData = new FormData();
      formData.append('file', file);
      if (options.audioFile) {
        formData.append('audio_file', options.audioFile);
      }
      formData.append('project_name', options.projectName || '');
      formData.append('language', options.language);
      formData.append('target_clips', String(options.targetClips));
      formData.append('auto_process', 'true');
      formData.append('auto_copyright_safe', String(Boolean(options.autoCopyrightSafe)));

      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${API_BASE}/videos/upload`);
      xhr.timeout = 0; // Allow multi-hour 30 GB stream uploads without browser timeout

      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) {
          const pct = Math.round((event.loaded / event.total) * 100);
          onProgress(pct);
        }
      };

      xhr.onload = () => {
        try {
          const data = JSON.parse(xhr.responseText || '{}');
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(data as ProjectRecord);
          } else {
            reject(new Error(data.message || data.detail || `Upload failed (HTTP ${xhr.status})`));
          }
        } catch {
          reject(new Error(`Upload failed with HTTP ${xhr.status}`));
        }
      };

      xhr.onerror = () => reject(new Error('Network error while uploading video. Check that the FastAPI server is running.'));
      xhr.send(formData);
    });
  },

  async importVideoUrl(payload: {
    url: string;
    project_name?: string;
    language: string;
    target_clips: number;
    auto_copyright_safe?: boolean;
  }): Promise<ProjectRecord> {
    const res = await fetch(`${API_BASE}/videos/import-url`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleResponse<ProjectRecord>(res);
  },

  async reprocessProject(
    projectId: string,
    payload?: { language?: string; target_clips?: number }
  ): Promise<ProjectRecord> {
    const res = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/process`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    });
    return handleResponse<ProjectRecord>(res);
  },

  async makeProjectFullScreen(projectId: string): Promise<ProjectRecord> {
    const res = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/make-full-screen`, {
      method: 'POST',
    });
    return handleResponse<ProjectRecord>(res);
  },

  async optimizeProjectViral(projectId: string): Promise<ProjectRecord> {
    const res = await fetch(`${API_BASE}/projects/${encodeURIComponent(projectId)}/optimize-viral`, {
      method: 'POST',
    });
    return handleResponse<ProjectRecord>(res);
  },

  async updateClipMetadata(
    projectId: string,
    clipId: string,
    payload: EditClipPayload
  ): Promise<ClipMetadata> {
    const res = await fetch(
      `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    );
    return handleResponse<ClipMetadata>(res);
  },

  async regenerateClip(
    projectId: string,
    clipId: string,
    payload: EditClipPayload
  ): Promise<ClipMetadata> {
    const res = await fetch(
      `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/regenerate`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    );
    return handleResponse<ClipMetadata>(res);
  },

  async autoMakeClipTransformative(
    projectId: string,
    clipId: string,
    apply = true
  ): Promise<ClipMetadata> {
    const res = await fetch(
      `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/transformative/auto?apply=${apply}`,
      { method: 'POST' }
    );
    return handleResponse<ClipMetadata>(res);
  },

  async uploadClipVoiceover(
    projectId: string,
    clipId: string,
    audioBlob: Blob,
    filename = 'voiceover.webm'
  ): Promise<ClipMetadata> {
    const form = new FormData();
    form.append('audio', audioBlob, filename);
    const res = await fetch(
      `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/transformative/voice`,
      { method: 'POST', body: form }
    );
    return handleResponse<ClipMetadata>(res);
  },

  async uploadClipMusic(
    projectId: string,
    clipId: string,
    file: File
  ): Promise<ClipMetadata> {
    const form = new FormData();
    form.append('audio', file, file.name);
    const res = await fetch(
      `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/music`,
      { method: 'POST', body: form }
    );
    return handleResponse<ClipMetadata>(res);
  },

  getClipStreamUrl(projectId: string, clipId: string, cacheBust?: string): string {
    const q = cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : '';
    return `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/stream${q}`;
  },

  getClipDownloadUrl(projectId: string, clipId: string): string {
    return `${API_BASE}/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/download`;
  },

  getMasterStreamUrl(projectId: string, masterId: string, cacheBust?: string): string {
    const q = cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : '';
    return `${API_BASE}/projects/${encodeURIComponent(projectId)}/master/${encodeURIComponent(masterId)}/stream${q}`;
  },

  getMasterDownloadUrl(projectId: string, masterId: string): string {
    return `${API_BASE}/projects/${encodeURIComponent(projectId)}/master/${encodeURIComponent(masterId)}/download`;
  },

  async autoMakeMasterTransformative(
    projectId: string,
    masterId: string,
    audioMode = ''
  ): Promise<MasterShort> {
    const q = audioMode ? `?audio_mode=${encodeURIComponent(audioMode)}` : '';
    const res = await fetch(
      `${API_BASE}/projects/${encodeURIComponent(projectId)}/master/${encodeURIComponent(masterId)}/transformative/auto${q}`,
      { method: 'POST' }
    );
    return handleResponse<MasterShort>(res);
  },

  getDownloadAllUrl(projectId: string): string {
    return `${API_BASE}/projects/${encodeURIComponent(projectId)}/download-all`;
  },

  // --- Story Studio API ---
  async listStories(): Promise<StoryProjectRecord[]> {
    const res = await fetch(`${API_BASE}/stories`);
    return handleResponse<StoryProjectRecord[]>(res);
  },

  async createStory(formData: FormData): Promise<StoryProjectRecord> {
    const res = await fetch(`${API_BASE}/stories`, {
      method: 'POST',
      body: formData,
    });
    return handleResponse<StoryProjectRecord>(res);
  },

  async getStory(storyId: string): Promise<StoryProjectRecord> {
    const res = await fetch(`${API_BASE}/stories/${encodeURIComponent(storyId)}`);
    return handleResponse<StoryProjectRecord>(res);
  },

  async updateAndRerenderStory(
    storyId: string,
    payload: UpdateStoryPayload
  ): Promise<StoryProjectRecord> {
    const res = await fetch(`${API_BASE}/stories/${encodeURIComponent(storyId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return handleResponse<StoryProjectRecord>(res);
  },

  async uploadSceneImage(
    storyId: string,
    sceneId: string,
    file: File
  ): Promise<StoryProjectRecord> {
    const form = new FormData();
    form.append('image', file);
    const res = await fetch(
      `${API_BASE}/stories/${encodeURIComponent(storyId)}/scenes/${encodeURIComponent(sceneId)}/image`,
      { method: 'POST', body: form }
    );
    return handleResponse<StoryProjectRecord>(res);
  },

  async deleteStory(storyId: string): Promise<void> {
    const res = await fetch(`${API_BASE}/stories/${encodeURIComponent(storyId)}`, {
      method: 'DELETE',
    });
    await handleResponse(res);
  },

  getStoryStreamUrl(storyId: string, cacheBust?: string): string {
    const q = cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : '';
    return `${API_BASE}/stories/${encodeURIComponent(storyId)}/stream${q}`;
  },

  getStoryDownloadUrl(storyId: string): string {
    return `${API_BASE}/stories/${encodeURIComponent(storyId)}/download`;
  },

  async getSettings(): Promise<SettingsStatus> {
    const res = await fetch(`${API_BASE}/settings`);
    return handleResponse<SettingsStatus>(res);
  },

  async testAIConnection(): Promise<{ ok: boolean; message: string }> {
    const res = await fetch(`${API_BASE}/settings/test-ai`, { method: 'POST' });
    return handleResponse<{ ok: boolean; message: string }>(res);
  },
};
