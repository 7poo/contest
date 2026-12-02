import { useCallback, useEffect, useRef, useState } from "react";
import Header from "./components/Header";
import PhoneFrame from "./components/PhoneFrame";
import SplashScreen from "./components/SplashScreen";
import GreetingScreen from "./components/GreetingScreen";
import TranscriptView from "./components/TranscriptView";
import WorkspaceArea, { type ChatTool } from "./components/workspace/WorkspaceArea";
import InputBar from "./components/InputBar";
import UtilitySheet from "./components/UtilitySheet";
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
  const toolOutputRef = useRef<HTMLDivElement>(null);

  const closeUtility = useCallback(() => {
    setUtilityOpen(false);
    window.setTimeout(() => document.getElementById("utility-toggle")?.focus(), 0);
  }, []);

  useEffect(() => { setUtilityOpen(false); setSelectedTool(null); }, [session?.session_id]);

  function selectTool(tool: ChatTool) {
    setSelectedTool(tool);
    setUtilityOpen(false);
    requestAnimationFrame(() => toolOutputRef.current?.querySelector<HTMLElement>(`[data-tool-output="${tool}"]`)?.scrollIntoView?.({ behavior: "smooth", block: "start" }));
  }

  return (
    <PhoneFrame voiceState={voice.voiceState} voiceLevel={voice.voiceLevel}>
      <main className="app">
        <div className="app-top">
          <Header />
        </div>
        <div className="app-content" role={isReady ? "region" : undefined}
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
            {chat.messages.length === 0 && (
              <GreetingScreen onAsk={(prompt) => void chat.askFreeText(prompt)} />
            )}
            <TranscriptView messages={chat.messages} />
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
            <div ref={toolOutputRef}>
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
              onClose={closeUtility}
              onNewConversation={() => { chat.newConversation(); closeUtility(); }}
              onOpenConversation={(id) => { void chat.openConversation(id); closeUtility(); }}
              onDeleteConversation={chat.deleteConversation}
              busy={chat.busy}
            >
              <div className="utility-tool-actions">
                {session?.ledger_variant === "expanded" && <button type="button" onClick={() => selectTool("bill")}>Chia hóa đơn</button>}
                <button type="button" onClick={() => selectTool("reconcile")}>Đối soát</button>
                <button type="button" onClick={() => selectTool("trends")}>Thu chi</button>
              </div>
            </UtilitySheet>
            <InputBar
              voice={voice}
              busy={chat.busy}
              disabled={false}
              onSubmitText={(text) => void chat.askFreeText(text)}
              onStartVoice={chat.startVoiceTurn}
              onStopVoice={chat.stopVoiceTurn}
              onStopSpeech={chat.stopSpeech}
              callAvailable={chat.callAvailable}
              callActive={chat.callActive}
              onToggleCall={chat.toggleCall}
              onSendCallUtterance={chat.sendCallUtterance}
              voiceFallbackNotice={chat.voiceFallbackNotice}
              utilityOpen={utilityOpen}
              onToggleUtility={() => setUtilityOpen(true)}
            />
          </>
        )}
      </main>
    </PhoneFrame>
  );
}
