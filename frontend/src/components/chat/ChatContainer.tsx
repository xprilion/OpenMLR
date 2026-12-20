import { Suspense, lazy, useState } from 'react';
import { X } from 'lucide-react';
import { MessageList } from '../MessageList';
import { InputArea } from '../InputArea';
import { ApprovalModal } from '../ApprovalModal';
import { TodoReviewDrawer } from '../TodoReviewDrawer';
import { QuestionDrawer } from '../QuestionDrawer';
import { ImageViewer } from '../ImageViewer';
import { useChat } from '../../context/ChatContext';
import { useProject, CORE_TABS } from '../../context/ProjectContext';
import { useCompute } from '../../context/ComputeContext';
import { nextMsgId } from '../../context/agentEventReducers';

const PdfViewer = lazy(() => import("../PdfViewer").then((m) => ({ default: m.PdfViewer })));
const TerminalPanel = lazy(() => import('../Terminal').then((m) => ({ default: m.Terminal })));
const EditorPanel = lazy(() => import('../EditorPanel').then((m) => ({ default: m.EditorPanel })));
const PaperStudio = lazy(() => import('../paper/PaperStudio').then((m) => ({ default: m.PaperStudio })));
const TAB_LABELS = { agent: 'Research', paper: 'Paper', editor: 'Files', terminal: 'Terminal', image: 'Image' };

export function ChatContainer() {
  const [terminalOpened, setTerminalOpened] = useState(false);
  const [paperOpened, setPaperOpened] = useState(false);
  const {
    messages,
    currentConvUuid,
    effectiveProcessing,
    effectiveTurnActive,
    conversationLoading,
    questionsPayload,
    approvalEvent,
    todoApprovalPayload,
    inputMode,
    inputText,
    sendMessage,
    handleStop,
    setInputMode,
    setInputText,
    setApprovalEvent,
    setTodoApprovalPayload,
    setQuestionsPayload,
    setCurrentConvStatus,
    setMessages,
  } = useChat();

  const {
    activeProject,
    mainTab,
    setMainTab,
    openFiles,
    activeFilePath,
    setActiveFilePath,
    handleCloseFile,
    imageTab,
    setImageTab,
  } = useProject();

  const { mcpServers, terminalConnected, setTerminalConnected } = useCompute();

  return (
    <div className="flex flex-col flex-1 overflow-hidden relative">
      {/* Focused tab bar with dynamic on-demand tabs */}
      <div
        role="tablist"
        className="flex items-center justify-between border-b border-border shrink-0 bg-surface px-2 sm:px-4 overflow-x-auto"
      >
        <div className="flex items-center gap-1">
          {CORE_TABS.map((id) => {
            const tab = { id, label: TAB_LABELS[id] };
            const isSelected = mainTab === tab.id;

            return (
              <div
                key={tab.id}
                className={`flex items-center gap-1 px-3 py-2 text-sm font-medium transition-colors border-b-2 group ${
                  isSelected ? 'text-primary border-primary' : 'text-text-dim hover:text-text border-transparent'
                }`}
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  className="flex items-center gap-1.5 focus:outline-none"
                  onClick={() => { if (tab.id === "terminal") setTerminalOpened(true); if (tab.id === "paper") setPaperOpened(true); setMainTab(tab.id); }}
                >
                  <span>{tab.label}</span>
                  {tab.id === 'editor' && openFiles.length > 0 && (
                    <span className="text-[10px] bg-primary/20 text-primary px-1.5 py-0.5 rounded-full font-semibold">
                      {openFiles.length}
                    </span>
                  )}
                  {tab.id === 'terminal' && (
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${
                        terminalConnected ? 'bg-success' : 'bg-text-dim'
                      }`}
                    />
                  )}
                </button>


              </div>
            );
          })}

          {/* Closable Image preview tab */}
          {imageTab && (
            <div
              className={`flex items-center gap-1 px-3 py-2 text-sm font-medium transition-colors border-b-2 group ${
                mainTab === 'image' ? 'text-primary border-primary' : 'text-text-dim hover:text-text border-transparent'
              }`}
            >
              <button type="button" className="truncate max-w-[120px]" onClick={() => setMainTab('image')}>
                {imageTab.path.split('/').pop()}
              </button>
              <button
                type="button"
                className="w-4 h-4 rounded flex items-center justify-center text-text-dim hover:text-error hover:bg-surface-hover transition-colors"
                onClick={() => {
                  setImageTab(null);
                  if (mainTab === 'image') setMainTab('agent');
                }}
                title="Close image"
                aria-label="Close preview tab"
              >
                <X className="w-3 h-3" />
              </button>
            </div>
          )}
        </div>

      </div>

      {/* Agent tab */}
      <div
        role="tabpanel"
        className={`flex flex-col flex-1 overflow-hidden relative ${mainTab === 'agent' ? '' : 'hidden'}`}
      >
        {messages.length === 0 && !effectiveProcessing && (
          <div className="flex flex-col items-center justify-center flex-1 text-center px-4 sm:px-6 py-8 sm:py-12">
            <div className="relative mb-8">
              <div
                className="absolute inset-0 rounded-full animate-[hero-glow_6s_ease-in-out_infinite]"
                style={{
                  background: 'radial-gradient(circle, rgba(59,130,246,0.12) 0%, transparent 70%)',
                  transform: 'scale(2.5)',
                }}
              />
              <img
                src="/logo-512.png"
                alt="OpenMLR"
                className="relative w-24 h-24 sm:w-32 sm:h-32 select-none pointer-events-none animate-[hero-float_6s_ease-in-out_infinite]"
                style={{ opacity: 0.35 }}
                draggable={false}
              />
            </div>
            <p className="text-lg sm:text-xl text-text-dim animate-[fade-in_0.6s_ease-out]">
              What would you like to research?
            </p>
            <div className="mt-6 flex flex-wrap justify-center gap-2 max-w-xl">
              {[
                ['Review literature', 'Review the literature on my research question. Compare the methods, evidence and limitations, and save verified sources.'],
                ['Design an experiment', 'Help me turn my research question into a testable hypothesis with matched baselines, metrics, a compute budget and reproducible experiments.'],
                ['Write a paper', 'Help me write a complete research paper from verified sources and real experiment results. Start by assessing the evidence and planning the outline.'],
              ].map(([label, prompt]) => <button key={label} type="button" onClick={() => setInputText(prompt)} className="text-sm px-3 py-2 border border-border rounded-lg hover:bg-surface-hover">{label}</button>)}
            </div>
          </div>
        )}

        {conversationLoading ? (
          <div className="flex-1 flex flex-col gap-4 p-6 animate-pulse">
            <div className="h-4 bg-surface-hover rounded w-3/4" />
            <div className="h-4 bg-surface-hover rounded w-1/2" />
            <div className="h-4 bg-surface-hover rounded w-5/6" />
            <div className="h-4 bg-surface-hover rounded w-2/3" />
          </div>
        ) : (
          <MessageList messages={messages} hasDrawerOpen={!!questionsPayload} visible={mainTab === 'agent'} />
        )}

        {approvalEvent && <ApprovalModal event={approvalEvent} onClose={() => setApprovalEvent(null)} />}

        {todoApprovalPayload && (
          <TodoReviewDrawer
            payload={todoApprovalPayload}
            onDone={() => {
              setTodoApprovalPayload(null);
              setCurrentConvStatus('processing');
            }}
            onClose={() => {
              setTodoApprovalPayload(null);
              setCurrentConvStatus('idle');
            }}
          />
        )}

        {questionsPayload && (
          <QuestionDrawer
            payload={questionsPayload}
            onDone={(summary, switchToExecute) => {
              setQuestionsPayload(null);
              setCurrentConvStatus('processing');
              setMessages((prev) => [
                ...prev,
                { id: nextMsgId(), role: 'user', content: `Answered:\n${summary}` },
              ]);
              if (switchToExecute) setInputMode('execute');
            }}
            onClose={() => setQuestionsPayload(null)}
          />
        )}

        <InputArea
          disabled={effectiveProcessing}
          showStop={effectiveTurnActive}
          mode={inputMode}
          onModeChange={setInputMode}
          text={inputText}
          onTextChange={setInputText}
          onSend={sendMessage}
          onStop={handleStop}
          mcpServers={mcpServers}
          projectUuid={activeProject?.uuid ?? null}
        />
      </div>

      {/* Editor tab */}
      <div
        role="tabpanel"
        className={`flex flex-col flex-1 overflow-hidden ${mainTab === 'editor' ? '' : 'hidden'}`}
      >
        <Suspense fallback={<div className="flex-1 flex items-center justify-center text-text-dim">Loading...</div>}>
          <EditorPanel
            openFiles={openFiles}
            activeFilePath={activeFilePath}
            onActivateFile={setActiveFilePath}
            onCloseFile={handleCloseFile}
          />
        </Suspense>
      </div>

      {/* Terminal tab */}
      <div
        role="tabpanel"
        className={`flex flex-col flex-1 overflow-hidden ${mainTab === 'terminal' ? '' : 'hidden'}`}
      >
        <Suspense fallback={<div className="flex-1 flex items-center justify-center text-text-dim">Loading...</div>}>
          {(terminalOpened || mainTab === 'terminal') && <TerminalPanel
            projectUuid={activeProject?.uuid || null}
            visible={mainTab === 'terminal'}
            onConnectionChange={setTerminalConnected}
          />}
        </Suspense>
      </div>

      {(paperOpened || mainTab === 'paper') && (
        <div role="tabpanel" className={`flex flex-col flex-1 overflow-hidden ${mainTab === 'paper' ? '' : 'hidden'}`}>
          <Suspense fallback={<div className="p-6 text-text-dim">Loading paper…</div>}>
            <PaperStudio key={currentConvUuid || "new"} />
          </Suspense>
        </div>
      )}

      {/* Image tab */}
      {mainTab === 'image' && imageTab && (
        imageTab.path.toLowerCase().endsWith('.pdf') ? (
          <div className="flex flex-col flex-1 min-h-0">
            <div className="p-3 border-b border-border flex items-center gap-3 text-sm">
              <span className="flex-1 truncate">{imageTab.path.split('/').pop()}</span>
              <a href={imageTab.url} target="_blank" rel="noreferrer" className="text-primary">Open PDF</a>
              <a href={imageTab.url} download className="text-primary">Download</a>
            </div>
            <Suspense fallback={<p className="p-4 text-text-dim">Loading PDF viewer…</p>}>
              <PdfViewer src={imageTab.url} />
            </Suspense>
          </div>
        ) : <ImageViewer src={imageTab.url} filename={imageTab.path.split('/').pop() || 'image'} />
      )}
    </div>
  );
}
