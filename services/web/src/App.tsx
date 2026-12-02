import Header from "./components/Header";
import PhoneFrame from "./components/PhoneFrame";
import SplashScreen from "./components/SplashScreen";
import GreetingScreen from "./components/GreetingScreen";
import TranscriptView from "./components/TranscriptView";
import WorkspaceArea from "./components/workspace/WorkspaceArea";
import InputBar from "./components/InputBar";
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

  return (
    <PhoneFrame voiceState={voice.voiceState} voiceLevel={voice.voiceLevel}>
      <main className="app">
        <Header />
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
              <GreetingScreen busy={chat.busy} onPick={(suggestion) => void chat.askSuggestion(suggestion, profile.as_of)} />
            )}
            <TranscriptView messages={chat.messages} />
            {chat.error && (
              <p role="alert" className="error">
                {chat.error}
              </p>
            )}
            <WorkspaceArea
              events={chat.events}
              sessionId={session?.session_id ?? null}
              session={session}
              profile={profile}
              token={session?.token ?? null}
              plans={plans}
              refetch={refetch}
              onPlanCommitted={() => chat.clearWorkspace()}
            />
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
            />
          </>
        )}
        <footer>FinTwin Live · Bản trình diễn</footer>
      </main>
    </PhoneFrame>
  );
}
