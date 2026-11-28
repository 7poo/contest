export type MascotMood = "idle" | "listening" | "processing" | "speaking";

interface MascotProps {
  size?: number;
  mood?: MascotMood;
}

/**
 * Gradient orb avatar. Deliberately an abstract, original gradient shape —
 * not a copy of MoMo's "Moni" mascot artwork or wordmark (see AGENTS.md /
 * docs/release-plan-fe.md F02.1: tone/color reference only, never the logo).
 */
export default function Mascot({ size = 44, mood = "idle" }: MascotProps) {
  return (
    <span
      className={"mascot mascot--" + mood}
      style={{ width: size, height: size }}
      role="img"
      aria-label={
        mood === "listening"
          ? "Đang nghe"
          : mood === "processing"
            ? "Đang xử lý"
            : mood === "speaking"
              ? "Đang trả lời"
              : "Trợ lý FinTwin"
      }
    >
      <span className="mascot-face" aria-hidden="true">
        <span className="mascot-eye" />
        <span className="mascot-eye" />
      </span>
    </span>
  );
}
