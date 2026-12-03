import Mascot from "./Mascot";

interface GreetingScreenProps {
  onAsk: (prompt: string) => void;
}

export default function GreetingScreen({ onAsk }: GreetingScreenProps) {
  return (
    <section className="greeting" aria-labelledby="greeting-title">
      <div className="greeting-head">
        <Mascot size={42} />
        <h1 id="greeting-title">Chào bạn, mình có thể giúp gì về tài chính hôm nay?</h1>
      </div>
      <p>Bấm mic và nói, hoặc gõ câu hỏi ở thanh cuối trang. Mình sẽ hỏi lại nếu còn thiếu thông tin.</p>
      <div className="greeting-feature">
        <div className="greeting-feature-caption">Bắt đầu với một câu hỏi</div>
        <button type="button" className="greeting-feature-card" onClick={() => onAsk("Giúp tôi lập ngân sách chi tiêu tháng này") }>
          <span className="greeting-feature-art" aria-hidden="true"><span>✦</span><strong>₫</strong><small>TIẾT KIỆM<br />MỖI NGÀY</small></span>
          <span className="greeting-feature-label">Lập ngân sách chi tiêu tháng này <small>Nhấn để hỏi trợ lý →</small></span>
        </button>
      </div>
    </section>
  );
}
