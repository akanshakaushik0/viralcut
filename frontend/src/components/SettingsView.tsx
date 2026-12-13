import React, { useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  HardDrive,
  KeyRound,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { api } from '../api/client';
import type { SettingsStatus } from '../types';

interface SettingsViewProps {
  settings: SettingsStatus | null;
  onRefresh: () => void;
}

export const SettingsView: React.FC<SettingsViewProps> = ({ settings, onRefresh }) => {
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [testing, setTesting] = useState(false);

  const handleTestAI = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.testAIConnection();
      setTestResult(res);
    } catch (err) {
      setTestResult({
        ok: false,
        message: err instanceof Error ? err.message : 'AI connection test failed.',
      });
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="rounded-2xl border border-white/10 bg-[#0e101b]/90 p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-xl font-bold text-white">Engine & API Configuration</h2>
            <p className="mt-1 text-xs text-slate-400">
              API keys are stored securely on the backend in <code className="text-violet-300">backend/.env</code> and never exposed to the browser.
            </p>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={onRefresh}
              className="rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-white/10 cursor-pointer"
            >
              Refresh Status
            </button>
            <button
              type="button"
              onClick={handleTestAI}
              disabled={testing}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-violet-600 to-blue-600 px-4 py-2 text-xs font-semibold text-white hover:from-violet-500 hover:to-blue-500 cursor-pointer"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {testing ? 'Testing...' : 'Test AI Connection'}
            </button>
          </div>
        </div>

        {testResult && (
          <div
            className={`mt-4 flex items-center gap-2 rounded-xl border p-3 text-xs ${
              testResult.ok
                ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200'
                : 'border-rose-500/30 bg-rose-500/10 text-rose-200'
            }`}
          >
            {testResult.ok ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            ) : (
              <XCircle className="h-4 w-4 text-rose-400" />
            )}
            <span>{testResult.message}</span>
          </div>
        )}

        <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-semibold text-white">
                <KeyRound className="h-4 w-4 text-violet-400" />
                AI Highlight Engine
              </span>
              {settings?.gemini_configured || settings?.openai_configured ? (
                <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                  Configured
                </span>
              ) : (
                <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-300">
                  API Key Needed
                </span>
              )}
            </div>
            <p className="mt-2 text-xs text-slate-400">
              Active Provider: <strong className="text-slate-200 uppercase">{settings?.ai_provider || 'gemini'}</strong> • Model:{' '}
              <code className="text-violet-300">{settings?.gemini_model || 'gemini-2.5-flash'}</code>
            </p>
          </div>

          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-semibold text-white">
                <Cpu className="h-4 w-4 text-blue-400" />
                Whisper Speech-to-Text
              </span>
              <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                {settings?.whisper_provider === 'local' ? 'Free Local' : 'API'}
              </span>
            </div>
            <p className="mt-2 text-xs text-slate-400">
              Model: <code className="text-blue-300">{settings?.whisper_model || 'base'}</code> • Languages: English, Hindi, Auto
            </p>
          </div>

          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-semibold text-white">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                FFmpeg Video Engine
              </span>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                  settings?.ffmpeg_available
                    ? 'bg-emerald-500/15 text-emerald-300'
                    : 'bg-rose-500/15 text-rose-300'
                }`}
              >
                {settings?.ffmpeg_available ? 'Ready' : 'Missing'}
              </span>
            </div>
            <p className="mt-2 truncate text-xs text-slate-400" title={settings?.ffmpeg_path}>
              Binary: {settings?.ffmpeg_path || 'Not detected'}
            </p>
          </div>

          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-semibold text-white">
                <HardDrive className="h-4 w-4 text-fuchsia-400" />
                Storage & Limits
              </span>
              <span className="text-xs font-semibold text-slate-200">
                {settings?.free_disk_mb ? `${(settings.free_disk_mb / 1024).toFixed(1)} GB free` : '—'}
              </span>
            </div>
            <p className="mt-2 text-xs text-slate-400">
              Max upload size:{' '}
              {(settings?.max_upload_size_mb ?? 30720) >= 1024
                ? `${((settings?.max_upload_size_mb ?? 30720) / 1024).toFixed(
                    (settings?.max_upload_size_mb ?? 30720) % 1024 === 0 ? 0 : 1
                  )} GB (${settings?.max_upload_size_mb ?? 30720} MB)`
                : `${settings?.max_upload_size_mb ?? 30720} MB`}{' '}
              • Adjustable via <code className="text-fuchsia-300">MAX_UPLOAD_SIZE_MB</code> in <code className="text-slate-300">backend/.env</code>
            </p>
          </div>
        </div>
      </div>

      {/* Cost Optimization & API Key Setup Guide */}
      <div className="rounded-2xl border border-white/10 bg-[#0e101b]/90 p-6 space-y-4">
        <h3 className="text-base font-bold text-white">
          Free-Tier Setup & Cost Optimization Guide
        </h3>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 text-xs text-slate-300 leading-relaxed">
          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4 space-y-2">
            <p className="font-semibold text-violet-300">1. Free Gemini API Key (Required for AI Highlights)</p>
            <p>
              Get a free-tier API key from Google AI Studio (<code className="text-slate-200">aistudio.google.com/apikey</code>).
              Gemini 2.5 Flash provides a generous free tier (rate-limited RPM/RPD, \$0 cost for personal & prototyping workloads; paid pay-as-you-go applies only if you upgrade billing).
            </p>
            <pre className="rounded-lg bg-black/50 p-2.5 text-[11px] text-emerald-300 overflow-x-auto">
{`# viralcut-ai/backend/.env
AI_PROVIDER=gemini
GEMINI_API_KEY=your_key_here
WHISPER_PROVIDER=local`}
            </pre>
          </div>

          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4 space-y-2">
            <p className="font-semibold text-blue-300">2. Zero-Cost Local Processing Stack</p>
            <ul className="list-disc pl-4 space-y-1 text-slate-400">
              <li><strong className="text-slate-200">FFmpeg + OpenCV</strong>: 100% free local audio extraction, face-tracked 9:16 crop & H.264 rendering.</li>
              <li><strong className="text-slate-200">faster-whisper (local)</strong>: 100% free offline English & Hindi speech-to-text with word timestamps.</li>
              <li><strong className="text-slate-200">Modular Providers</strong>: Switch <code className="text-slate-200">AI_PROVIDER=openai</code> or <code className="text-slate-200">WHISPER_PROVIDER=openai</code> anytime if desired.</li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
};
