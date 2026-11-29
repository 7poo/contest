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
    <PhoneFrame>
      <main className="app">
        <Header />
        {!isReady && (
          <SplashScreen
            hasSession={session !== null}
            connecting={connection === "connecting"}
            error={error}
            onStart={createSession}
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
              onSubmitViaMic={(text, micPermission) => void chat.askViaMic(text, micPermission)}
              voiceFallbackNotice={chat.voiceFallbackNotice}
            />
          </>
        )}
        <footer>FinTwin Live · Bản trình diễn</footer>
      </main>
    </PhoneFrame>
  );
}
