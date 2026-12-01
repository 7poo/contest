import Mascot from "./Mascot";

interface HeaderProps {
  title?: string;
}

export default function Header({ title = "FinTwin Live" }: HeaderProps) {
  return (
    <header className="header">
      <div className="brand">
        <Mascot size={28} />
        <span className="brand-copy"><strong>{title}</strong><small>Trợ lý tài chính</small></span>
      </div>
      <span className="demo-badge">Dữ liệu demo</span>
    </header>
  );
}
