import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { api } from '../../api';
import { useChat } from '../../context/ChatContext';
import { useProject } from '../../context/ProjectContext';

interface Section { id: string; title: string; subsections?: Section[] }
interface Paper { title: string; outline: Section[]; sections: Record<string, string>; bibliography: Record<string, string>[] }
interface Checks { ready: boolean; sections_written: number; sections_total: number; blockers: string[]; warnings: string[] }
interface Snapshot { paper: Paper | null; draft: string; checks: Checks }

function download(name: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url; link.download = name; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function PaperStudio() {
  const { currentConvUuid, effectiveTurnActive, resources, setInputText } = useChat();
  const { setMainTab, triggerFileTreeRefresh } = useProject();
  const draftKey = `openmlr-paper-revision-${currentConvUuid}`;
  const [localDraft] = useState(() => {
    try { return JSON.parse(sessionStorage.getItem(draftKey) || 'null') as { selected: string; content: string; original: string } | null; }
    catch { return null; }
  });
  const loadedRef = useRef(false);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [selected, setSelected] = useState(localDraft?.selected || '');
  const [content, setContent] = useState(localDraft?.content || '');
  const [original, setOriginal] = useState(localDraft?.original || '');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [reload, setReload] = useState(0);
  const dirty = content !== original;
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  useEffect(() => {
    if (!currentConvUuid) { setLoading(false); return; }
    if (dirtyRef.current && loadedRef.current) return;
    let cancelled = false;
    setLoading(true);
    api.getPaper(currentConvUuid).then((data: Snapshot) => {
      if (!cancelled) {
        loadedRef.current = true; setSnapshot(data);
        if (!dirtyRef.current) {
          const id = selectedRef.current || data.paper?.outline[0]?.id || '';
          setSelected(id); setContent(data.paper?.sections[id] || '');
          setOriginal(data.paper?.sections[id] || ''); setError('');
        }
      }
    }).catch((err: Error) => { if (!cancelled) setError(err.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [currentConvUuid, effectiveTurnActive, resources, reload]);

  useEffect(() => {
    try {
      if (dirty) sessionStorage.setItem(draftKey, JSON.stringify({ selected, content, original }));
      else sessionStorage.removeItem(draftKey);
    } catch { /* The editor still works when browser storage is unavailable. */ }
  }, [dirty, draftKey, selected, content, original]);

  const askAgent = (text: string) => { setInputText(text); setMainTab('agent'); };
  const save = async () => {
    if (!currentConvUuid || effectiveTurnActive) return;
    setSaving(true); setError('');
    try {
      await api.savePaperSection(currentConvUuid, selected, content, original);
      setOriginal(content); dirtyRef.current = false;
      triggerFileTreeRefresh(); setReload((r) => r + 1);
    } catch (err) { setError((err as Error).message); }
    finally { setSaving(false); }
  };
  const exportSource = async (format: 'markdown' | 'latex' | 'bibtex') => {
    if (!currentConvUuid) return;
    try {
      const data = await api.exportPaper(currentConvUuid);
      download({ markdown: 'paper.md', latex: 'paper.tex', bibtex: 'references.bib' }[format], data[format]);
    } catch (err) { setError((err as Error).message); }
  };

  const button = 'px-3 py-1.5 text-sm rounded-lg border border-border hover:bg-surface-hover disabled:opacity-40';
  const paper = snapshot?.paper;
  const sections = paper?.outline.flatMap((s) => [s, ...(s.subsections || [])]) || [];
  return (
    <div className="flex flex-col flex-1 min-h-0">
      {error && <div role="alert" className="p-3 text-error border-b border-border">{error} <button className={button} onClick={() => setReload((r) => r + 1)}>Retry</button></div>}
      {loading && !snapshot ? <p role="status" className="p-6 text-text-dim">Loading manuscript…</p> : !paper ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-4 p-8 text-center">
          <h2 className="text-xl font-semibold">Your research manuscript</h2>
          <p className="max-w-md text-text-dim">Draft sections with the agent. The paper, citations and source files will appear here as they are saved.</p>
          <button className={button} onClick={() => askAgent('Help me plan a complete research paper. Start with the research question, available evidence, baselines and experiments, then propose an outline with limitations and reproducibility details.')}>Plan a paper</button>
        </div>
      ) : (
        <>
          <header className="p-4 border-b border-border flex flex-wrap items-center gap-3">
            <div className="flex-1 min-w-0"><h2 className="font-semibold truncate">{paper.title}</h2>
              <p role="status" className="text-xs text-text-dim">{snapshot.checks.sections_written}/{snapshot.checks.sections_total} sections complete · {snapshot.checks.ready ? 'Structure and citation keys checked' : 'Draft needs attention'}{dirty ? ' · Unsaved revision' : ''}</p>
            </div>
            <button className={button} disabled={dirty || effectiveTurnActive} onClick={() => askAgent('Review the current manuscript against its sources and experiment logs. Use writing check, verify claims and citations, and identify missing baselines, uncertainty estimates, limitations and reproducibility details. Do not invent evidence.')}>Review with agent</button>
            <details className="relative"><summary className={`${button} cursor-pointer`}>Export sources</summary>
              <div className="absolute right-0 z-10 bg-surface border border-border rounded-lg p-2 flex flex-col gap-2">
                {(['markdown', 'latex', 'bibtex'] as const).map((format) => <button key={format} className={button} disabled={dirty || effectiveTurnActive} onClick={() => exportSource(format)}>{format === 'markdown' ? 'Markdown' : format === 'latex' ? 'LaTeX' : 'BibTeX'}</button>)}
              </div>
            </details>
          </header>
          <div className="p-3 border-b border-border flex flex-wrap items-center gap-2">
            <label htmlFor="paper-section" className="text-sm">Section</label>
            <select id="paper-section" value={selected} disabled={dirty || saving} onChange={(e) => { const id = e.target.value; setSelected(id); setContent(paper.sections[id] || ""); setOriginal(paper.sections[id] || ""); }} className="bg-surface border border-border rounded-lg px-2 py-1 text-sm max-w-full">
              {sections.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
            </select>
            <button className={button} disabled={!dirty || saving || effectiveTurnActive} onClick={save}>{saving ? 'Saving…' : 'Save revision'}</button>
            {dirty && <button className={button} disabled={saving} onClick={() => { setContent(original); dirtyRef.current = false; setReload((r) => r + 1); }}>Discard revision</button>}
            {effectiveTurnActive && <span className="text-xs text-text-dim">Agent is working. Editing resumes when it finishes.</span>}
          </div>
          <div className="flex flex-col lg:flex-row flex-1 min-h-0 overflow-auto">
            <textarea aria-label="Section content" value={content} onChange={(e) => { dirtyRef.current = e.target.value !== original; setContent(e.target.value); }} readOnly={effectiveTurnActive || saving} className="min-h-64 lg:min-h-0 lg:w-1/2 flex-1 p-5 bg-bg text-text font-mono text-sm resize-none border-b lg:border-r border-border focus:outline-none" placeholder="Write this section with citations such as [@source-key]." />
            <div className="lg:w-1/2 flex-1 p-6 overflow-auto"><div className="prose max-w-none"><ReactMarkdown remarkPlugins={[remarkGfm]}>{snapshot.draft}</ReactMarkdown></div></div>
          </div>
          <details className="border-t border-border p-3 max-h-48 overflow-auto text-sm">
            <summary className="cursor-pointer text-text-dim">Manuscript checks and source verification</summary>
            <ul className="mt-2 list-disc pl-5">{[...snapshot.checks.blockers, ...snapshot.checks.warnings].map((text, i) => <li key={i}>{text}</li>)}</ul>
          </details>
        </>
      )}
    </div>
  );
}
