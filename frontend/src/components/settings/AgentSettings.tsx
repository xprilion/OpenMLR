

import { useState, useEffect, useCallback } from 'react';
import { api } from '../../api';

export function AgentSettings() {
  const [form, setForm] = useState({
    default_model: '',
    research_model: '',
    yolo_mode: false,
    context_window: 0,
    max_output_tokens: 2048,
  });
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState('');

  useEffect(() => {
    api.getSettings().then((d) => {
      const s = d.settings || {};
      if (s.agent) {
        setForm((prev) => ({
          ...prev,
          default_model: s.agent.default_model || '',
          research_model: s.agent.research_model || '',
          yolo_mode: s.agent.yolo_mode === true,
          context_window: s.agent.context_window ?? 0,
          max_output_tokens: s.agent.max_output_tokens ?? 2048,
        }));
      }
    }).catch(() => {});
  }, []);

  const flash = useCallback((msg: string) => {
    setSaveMsg(msg);
    setTimeout(() => setSaveMsg(''), 2000);
  }, []);

  const save = async () => {
    setSaving(true);
    try {
      await api.updateSetting('agent', 'default_model', form.default_model);
      await api.updateSetting('agent', 'research_model', form.research_model);
      await api.updateSetting('agent', 'context_window', form.context_window);
      await api.updateSetting('agent', 'max_output_tokens', form.max_output_tokens);
      await api.updateSetting('agent', 'yolo_mode', form.yolo_mode);
      flash('Saved');
    } catch {
      flash('Error saving');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      {saveMsg && (
        <div className="mb-4 px-4 py-2 bg-success/10 text-success rounded-lg text-sm">
          {saveMsg}
        </div>
      )}
      
      <p className="text-text-dim mb-6">
        Model used for new conversations. Leave blank to auto-detect from configured providers.
      </p>
      
      <div className="flex flex-col gap-5 mb-8">
        <div>
          <label className="block text-sm font-medium text-text mb-2" htmlFor="default-model">Default Model</label>
          <input
            id="default-model"
            type="text"
            className="w-full bg-bg border border-border rounded-lg px-4 py-3 text-text placeholder-text-dim focus:border-primary focus:outline-none transition-colors"
            placeholder="auto-detect (e.g. anthropic/claude-sonnet-4)"
            value={form.default_model}
            onChange={(e) => setForm((f) => ({ ...f, default_model: e.target.value }))}
          />
        </div>
        
        <div>
          <label className="block text-sm font-medium text-text mb-2" htmlFor="research-model">Research / Title Model (cheaper)</label>
          <input
            id="research-model"
            type="text"
            className="w-full bg-bg border border-border rounded-lg px-4 py-3 text-text placeholder-text-dim focus:border-primary focus:outline-none transition-colors"
            placeholder="same as selected model (e.g. ollama/qwen3:8b)"
            value={form.research_model}
            onChange={(e) => setForm((f) => ({ ...f, research_model: e.target.value }))}
          />
        </div>
        
        <div>
          <label className="block text-sm font-medium mb-2" htmlFor="context-window">Context window (tokens)</label>
          <input id="context-window" type="number" min={0} step={1024} value={form.context_window} onChange={(e) => setForm((f) => ({ ...f, context_window: Number(e.target.value) }))} className="w-full bg-bg border border-border rounded-lg px-4 py-3" />
          <p className="text-sm text-text-dim mt-2">0 uses a conservative default (4,096 for local models). Match the context configured in Ollama or LM Studio. This setting does not resize the server.</p>
        </div>
        <div>
          <label className="block text-sm font-medium mb-2" htmlFor="output-tokens">Maximum response tokens</label>
          <input id="output-tokens" type="number" min={128} step={128} value={form.max_output_tokens} onChange={(e) => setForm((f) => ({ ...f, max_output_tokens: Number(e.target.value) }))} className="w-full bg-bg border border-border rounded-lg px-4 py-3" />
          <p className="text-sm text-text-dim mt-2">Draft one section at a time. Space for the response is reserved before each call.</p>
        </div>
        <div className="flex items-center gap-3 p-4 bg-surface rounded-lg border border-border">
          <input
            type="checkbox"
            id="yolo-mode"
            className="w-5 h-5 rounded border-border text-primary focus:ring-primary cursor-pointer"
            checked={form.yolo_mode}
            onChange={(e) => setForm((f) => ({ ...f, yolo_mode: e.target.checked }))}
          />
          <label htmlFor="yolo-mode" className="cursor-pointer">
            <span className="font-medium text-text block">YOLO Mode</span>
            <span className="text-sm text-text-dim">Auto-approve all tool calls</span>
          </label>
        </div>
      </div>
      
      <button 
        className="w-full py-3 bg-primary text-white rounded-lg font-medium hover:bg-primary-hover transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        onClick={save} 
        disabled={saving}
      >
        {saving ? 'Saving...' : 'Save Agent Settings'}
      </button>
    </div>
  );
}
