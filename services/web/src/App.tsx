import { useCallback, useEffect, useRef, useState } from "react";
import Header from "./components/Header";
import PhoneFrame from "./components/PhoneFrame";
import SplashScreen from "./components/SplashScreen";
import GreetingScreen from "./components/GreetingScreen";
import TranscriptView from "./components/TranscriptView";
import WorkspaceArea, { type ChatTool } from "./components/workspace/WorkspaceArea";
import InputBar from "./components/InputBar";
import UtilitySheet from "./components/UtilitySheet";
import DemoTransferCard, { DemoSplitCard, demoTransferEnabled, parseDemoSplit, parseDemoTransfer, type DemoTransfer } from "./components/DemoTransferCard";
import { useSession } from "./state/session";
import { useAgentChat } from "./state/chat";
import { useMicDemo } from "./voice/useMicDemo";

export default function App() {
  const {
    session,
    profile,
    plans,
    connection,
    error,
    isReady,
    createSession,
    refetch,
  } = useSession();
  const voice = useMicDemo();
  const chat = useAgentChat(profile, session, voice);
  const [utilityOpen, setUtilityOpen] = useState(false);
  const [selectedTool, setSelectedTool] = useState<ChatTool | null>(null);
  const [composerRevision, setComposerRevision] = useState(0);
  const toolOutputRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const openBillAfterSessionRef = useRef(false);

  const closeUtility = useCallback(() => {
    setUtilityOpen(false);
    window.setTimeout(() => document.getElementById("utility-toggle")?.focus({ preventScroll: true }), 0);
  }, []);

  useEffect(() => {
    setUtilityOpen(false);
    setSelectedTool(openBillAfterSessionRef.current && session?.ledger_variant === "expanded" ? "bill" : null);
    openBillAfterSessionRef.current = false;
  }, [session?.session_id]);

  function selectTool(tool: ChatTool) {
    chat.endCall();
    setSelectedTool(tool);
    setUtilityOpen(false);
    requestAnimationFrame(() => {
      contentRef.current?.scrollTo?.({ top: 0 });
      toolOutputRef.current?.querySelector<HTMLElement>(".tool-page-head h1")?.focus({ preventScroll: true });
    });
  }

  const [demoTransfer, setDemoTransfer] = useState<DemoTransfer | null>(null);
  const [demoSplit, setDemoSplit] = useState<ReturnType<typeof parseDemoSplit>>(null);
  useEffect(() => { setDemoTransfer(null); setDemoSplit(null); }, [session?.session_id, chat.conversationId]);

  function submitText(text: string) {
    const split = demoTransferEnabled() ? parseDemoSplit(text, session?.profile_id) : null;
    setDemoSplit(split);
    if (split) {
      setDemoTransfer(null);
      chat.addLocalExchange(text, "Mình chia đều giúp bạn, phần từng người ở thẻ bên dưới.");
      return;
    }
    const parsed = demoTransferEnabled() ? parseDemoTransfer(text, session?.profile_id) : null;
    if (!parsed) {
      setDemoTransfer(null);
      void chat.askFreeText(text);
      return;
    }
    chat.addLocalExchange(text, `Mình đã soạn lệnh chuyển cho ${parsed.recipient}. Bạn kiểm tra rồi bấm Xác nhận trên màn hình nhé.`);
    setDemoTransfer({ id: crypto.randomUUID(), ...parsed });
  }

  function closeTool() {
    setSelectedTool(null);
    requestAnimationFrame(() => document.getElementById("utility-toggle")?.focus({ preventScroll: true }));
  }

  return (
    <PhoneFrame>
      <main className="app">
        <div className="app-top">
          <Header />
        </div>
        <div ref={contentRef} className={"app-content" + (selectedTool ? " app-content--tool" : "")} role={isReady ? "region" : undefined}
          aria-label={isReady ? "Nội dung hội thoại" : undefined} tabIndex={isReady ? 0 : undefined}>
          {!isReady && (
            <SplashScreen
              hasSession={session !== null}
              connecting={connection === "connecting"}
              error={error}
              onStart={(profileId) => void createSession(profileId)}
              onStartExpanded={(profileId) => void createSession(profileId, "expanded")}
              onRetry={refetch}
            />
          )}
          {isReady && profile && (
            <>
            <div className="chat-content" hidden={selectedTool !== null}>
            {chat.messages.length === 0 && (
              <GreetingScreen onAsk={(prompt) => void chat.askFreeText(prompt)} />
            )}
            <TranscriptView messages={chat.messages} />
            {demoSplit && <DemoSplitCard split={demoSplit} />}
            {demoTransfer && <DemoTransferCard key={demoTransfer.id} transfer={demoTransfer} />}
            {chat.error && (
              <p role="alert" className="error">
                {chat.error}
              </p>
            )}
            {chat.events.some((event) => event.type !== "ui.draft") && (
              <WorkspaceArea
                mode="results"
                events={chat.events}
                sessionId={session?.session_id ?? null}
                session={session}
                profile={profile}
                token={session?.token ?? null}
                plans={plans}
                refetch={refetch}
                onPlanCommitted={() => chat.clearWorkspace()}
              />
            )}
            </div>
            <div ref={toolOutputRef}>
            {selectedTool && <div className="tool-page-head">
              <button type="button" className="tool-back" onClick={closeTool}>← Trở lại trò chuyện</button>
              <h1 tabIndex={-1}>{selectedTool === "bill" ? "Chia hóa đơn" : selectedTool === "reconcile" ? "Đối soát giao dịch" : "Thu chi theo tháng"}</h1>
            </div>}
            <WorkspaceArea
              mode="tools"
              events={chat.events}
              sessionId={session?.session_id ?? null}
              session={session}
              profile={profile}
              token={session?.token ?? null}
              plans={plans}
              refetch={refetch}
              onPlanCommitted={() => chat.clearWorkspace()}
              selectedTool={selectedTool}
              onStartBillDemo={() => {
                openBillAfterSessionRef.current = true;
                void createSession(session?.profile_id ?? "standard", "expanded");
              }}
            />
            </div>
            </>
          )}
        </div>
        {isReady && profile && (
          <>
            <UtilitySheet
              open={utilityOpen}
              conversations={chat.conversations}
              activeId={chat.conversationId}
              onNewConversation={() => { chat.newConversation(); setComposerRevision((value) => value + 1); closeUtility(); }}
              onOpenConversation={(id) => { void chat.openConversation(id); setComposerRevision((value) => value + 1); closeUtility(); setSelectedTool(null); }}
              onDeleteConversation={chat.deleteConversation}
              busy={chat.busy}
              onClose={closeUtility}
            >
              <div className="utility-tool-actions">
                <button type="button" aria-label="Chia hóa đơn" onClick={() => selectTool("bill")}><span className="utility-tool-icon"><ToolIcon name="bill" /></span><span><strong>Chia hóa đơn</strong><small>Đọc ảnh và chia khoản chi</small></span><span className="utility-tool-arrow" aria-hidden="true">›</span></button>
                <button type="button" aria-label="Đối soát" onClick={() => selectTool("reconcile")}><span className="utility-tool-icon"><ToolIcon name="reconcile" /></span><span><strong>Đối soát</strong><small>Kiểm tra và bổ sung giao dịch</small></span><span className="utility-tool-arrow" aria-hidden="true">›</span></button>
                <button type="button" aria-label="Thu chi" onClick={() => selectTool("trends")}><span className="utility-tool-icon"><ToolIcon name="trends" /></span><span><strong>Thu chi</strong><small>Xem xu hướng theo tháng</small></span><span className="utility-tool-arrow" aria-hidden="true">›</span></button>
              </div>
            </UtilitySheet>
            <div hidden={selectedTool !== null}><InputBar
              key={`${session?.session_id}:${composerRevision}`}
              voice={voice}
              busy={chat.busy}
              disabled={false}
              onSubmitText={submitText}
              onSubmitImage={(text, image) => chat.askWithImage(text, image)}
              onStartVoice={chat.startVoiceTurn}
              onStopVoice={chat.stopVoiceTurn}
              onStopSpeech={chat.stopSpeech}
              callAvailable={chat.callAvailable}
              callActive={chat.callActive}
              callConnecting={chat.callConnecting}
              callMuted={chat.callMuted}
              callAutomatic={chat.callAutomatic}
              onToggleCallMic={chat.toggleCallMic}
              onToggleCall={chat.toggleCall}
              onSendCallUtterance={chat.sendCallUtterance}
              voiceFallbackNotice={chat.voiceFallbackNotice}
              utilityOpen={utilityOpen}
              onToggleUtility={() => setUtilityOpen(true)}
            /></div>
          </>
        )}
      </main>
    </PhoneFrame>
  );
}

function ToolIcon({ name }: { name: ChatTool }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      {name === "bill" && <><path d="M5 3h14v18l-3-2-4 2-4-2-3 2V3Z" /><path d="M8 8h8M8 12h8M8 16h4" /></>}
      {name === "reconcile" && <><path d="M4 7h14l-3-3M20 17H6l3 3" /><path d="m18 7-3 3M6 17l3-3" /></>}
      {name === "trends" && <><path d="M4 20h16M6 17v-5M12 17V7M18 17v-9" /><path d="m5 8 6-4 4 2 4-3" /></>}
    </svg>
  );
}
