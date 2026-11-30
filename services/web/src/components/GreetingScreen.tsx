import Mascot from "./Mascot";

/** First screen of a conversation: no canned prompts, just how to start talking. */
export default function GreetingScreen() {
  return (
    <section className="greeting" aria-labelledby="greeting-title">
      <Mascot size={56} />
      <h1 id="greeting-title">Chào bạn, mình có thể giúp gì về tài chính hôm nay?</h1>
      <p>Bấm mic và nói, hoặc gõ câu hỏi ở thanh cuối trang. Mình sẽ hỏi lại nếu còn thiếu thông tin.</p>
    </section>
  );
}
