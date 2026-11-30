import { useEffect } from "react";
import Header from "./components/Header";
import SplashScreen from "./components/SplashScreen";
import GreetingScreen from "./components/GreetingScreen";
import TranscriptView from "./components/TranscriptView";
import WorkspaceArea from "./components/workspace/WorkspaceArea";
import ProfileEditor from "./components/ProfileEditor";
import InputBar from "./components/InputBar";
import { useSession } from "./state/session";
import { useConversation } from "./state/conversation";
import { usePlanDraft } from "./state/plan";
import { useVoiceInput } from "./voice/useVoiceInput";

export default function App() {
  const { session, profile, plans, connection, error, isReady, createSession, refetch } = useSession();
  const token = session?.token ?? null;
  const voice = useVoiceInput(token);
  const draft = usePlanDraft(token, profile, { onCommitted: () => undefined, refetch });
  const chat = useConversation({
    token,
    sessionId: session?.session_id ?? null,
    snapshotId: profile?.snapshot_id ?? null,
    voice,
    onDraft: draft.adoptDraft,
  });

  // Each spoken utterance is one conversation turn. The transcript is untrusted input: the
  // server validates it and asks back about unclear amounts (it also gets the other amounts
  // the recognizer heard), and nothing is saved without a confirm tap.
  const heard = voice.lastTranscript;
  useEffect(() => {
    if (!heard) return;
    void chat.send(heard.transcript, { fromVoice: true, heardAlternatives: heard.amount_alternatives_vnd });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one send per new transcript id
  }, [heard?.id]);

  return (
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
          <ProfileEditor token={token} profile={profile} onCommitted={() => undefined} refetch={refetch} />
          {chat.messages.length === 0 && <GreetingScreen />}
          <TranscriptView messages={chat.messages} />
          {chat.error && (
            <p role="alert" className="error">
              {chat.error}
            </p>
          )}
          <WorkspaceArea cards={chat.cards} profile={profile} plans={plans} draft={draft} />
          <InputBar
            voice={voice}
            busy={chat.busy}
            disabled={false}
            onSubmitText={(text) => void chat.send(text)}
            onInterrupt={chat.interrupt}
          />
        </>
      )}
      <footer>FinTwin Live · Dữ liệu giả lập cho mục đích trình diễn</footer>
    </main>
  );
}
