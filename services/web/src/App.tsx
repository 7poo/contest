import Header from "./components/Header";
import SplashScreen from "./components/SplashScreen";
import GreetingScreen from "./components/GreetingScreen";
import TranscriptView from "./components/TranscriptView";
import WorkspaceArea from "./components/workspace/WorkspaceArea";
import InputBar from "./components/InputBar";
import { useSession } from "./state/session";
import { useDemoChat } from "./state/chat";
import { useMicDemo } from "./voice/useMicDemo";

export default function App() {
  const { session, profile, connection, error, isReady, createSession, retryProfile } = useSession();
  const voice = useMicDemo();
  const chat = useDemoChat(profile, session?.token ?? null, voice);

  return (
    <main className="app">
      <Header />
      {!isReady && (
        <SplashScreen
          hasSession={session !== null}
          connecting={connection === "connecting"}
          error={error}
          onStart={createSession}
          onRetry={retryProfile}
        />
      )}
      {isReady && profile && (
        <>
          {chat.messages.length === 0 && (
            <GreetingScreen busy={chat.busy} onPick={(suggestion) => void chat.askSuggestion(suggestion, profile.snapshot.as_of)} />
          )}
          <TranscriptView messages={chat.messages} />
          {chat.error && (
            <p role="alert" className="error">
              {chat.error}
            </p>
          )}
          <WorkspaceArea result={chat.workspace} balanceVnd={profile.snapshot.balance_vnd} />
          <InputBar
            voice={voice}
            busy={chat.busy}
            disabled={false}
            onSubmitText={(text) => void chat.askFreeText(text, profile.snapshot.as_of)}
          />
        </>
      )}
      <footer>FinTwin Live · Dữ liệu giả lập cho mục đích trình diễn</footer>
    </main>
  );
}
