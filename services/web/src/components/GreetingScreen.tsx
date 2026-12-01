import Mascot from "./Mascot";

export default function GreetingScreen() {
  return (
    <section className="greeting" aria-labelledby="greeting-title">
      <div className="greeting-head">
        <Mascot size={42} />
        <h1 id="greeting-title">Chào bạn, mình có thể giúp gì về tài chính hôm nay?</h1>
      </div>
      <p>Hãy kể tình hình hoặc điều bạn đang cân nhắc. Mình sẽ gợi ý bước tiếp theo dựa trên cuộc trò chuyện.</p>
    </section>
  );
}
