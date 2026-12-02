import Mascot from "./Mascot";

interface HeaderProps {
  title?: string;
}

export default function Header({ title = "FinTwin Live" }: HeaderProps) {
  return (
    <header className="header">
      <div className="brand">
        <Mascot size={28} />
        <span>{title}</span>
      </div>
      <span className="demo-badge">Dữ liệu demo</span>
    </header>
  );
}
