import Mascot from "./Mascot";
import { SUGGESTIONS, type Suggestion } from "../state/chat";

interface GreetingScreenProps {
  onPick: (suggestion: Suggestion) => void;
  busy: boolean;
}

export default function GreetingScreen({ onPick, busy }: GreetingScreenProps) {
  return (
    <section className="greeting" aria-labelledby="greeting-title">
      <Mascot size={56} />
      <h1 id="greeting-title">Chào bạn, mình có thể giúp gì về tài chính hôm nay?</h1>
      <p>Chọn một gợi ý bên dưới hoặc gõ câu hỏi của riêng bạn ở thanh nhập cuối trang.</p>
      <div className="suggestion-list" role="group" aria-label="Gợi ý câu hỏi">
        {SUGGESTIONS.map((suggestion) => (
          <button
            key={suggestion.id}
            type="button"
            className="suggestion-chip"
            disabled={busy}
            aria-busy={busy}
            onClick={() => onPick(suggestion)}
          >
            <span aria-hidden="true">{suggestion.icon}</span> {suggestion.label}
          </button>
        ))}
      </div>
    </section>
  );
}
