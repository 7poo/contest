import { useEffect, useRef, useState } from "react";
import { DEMO_PEOPLE, personForProfile } from "../demo/people";

/**
 * Chuyển tiền MÔ PHỎNG cho video demo: chỉ chạy ở giao diện, không gọi server,
 * không ghi sổ, không đổi số dư. Tắt mặc định (bật bằng VITE_DEMO_TRANSFER=1).
 */
export interface DemoTransfer {
  id: string;
  recipient: string;
  amountVnd: number;
}

export const demoTransferEnabled = () => import.meta.env.VITE_DEMO_TRANSFER === "1";

export function parseDemoTransfer(text: string, profileId?: string): Omit<DemoTransfer, "id"> | null {
  const folded = text.toLocaleLowerCase("vi").normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/g, "d");
  if (!/^\s*(?:(?:ban|hay|giup|minh|toi|bay gio)\s+)*chuyen\b/.test(folded)) return null;
  const me = personForProfile(profileId).participantId;
  const person = DEMO_PEOPLE.find((candidate) => {
    const name = candidate.name.toLocaleLowerCase("vi").normalize("NFD").replace(/\p{M}/gu, "");
    return candidate.participantId !== me && new RegExp(`\\bcho (?:ban )?${name}\\b`).test(folded);
  });
  const match = folded.match(/(\d{1,3}(?:\.\d{3})+|\d+)\s*(trieu|nghin|ngan|k)?\b/);
  if (!person || !match) return null;
  const unit = match[2] === "trieu" ? 1_000_000 : match[2] ? 1_000 : 1;
  const amountVnd = Number(match[1]!.replace(/\./g, "")) * unit;
  if (!Number.isSafeInteger(amountVnd) || amountVnd < 1_000) return null;
  return { recipient: person.name, amountVnd };
}

/** "Chia (đều) 294.800 đồng cho 4 người" → phần mỗi người; phần dư dồn cho người đầu. */
export function parseDemoSplit(text: string, profileId?: string): { total: number; shares: { name: string; amountVnd: number }[] } | null {
  const folded = text.toLocaleLowerCase("vi").normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/g, "d");
  const match = folded.match(/^\s*(?:(?:ban|hay|giup|minh)\s+)*chia (?:deu )?(\d{1,3}(?:\.\d{3})+|\d{4,})\s*(?:dong|d)?\s*cho ([2-4]) nguoi/);
  if (!match) return null;
  const total = Number(match[1]!.replace(/\./g, ""));
  const count = Number(match[2]);
  if (!Number.isSafeInteger(total) || total < count) return null;
  const me = personForProfile(profileId);
  const people = [me, ...DEMO_PEOPLE.filter((person) => person.participantId !== me.participantId)].slice(0, count);
  const base = Math.floor(total / count);
  return { total, shares: people.map((person, index) => ({ name: person.name, amountVnd: index === 0 ? total - base * (count - 1) : base })) };
}

const vnd = (amount: number) => `${new Intl.NumberFormat("vi-VN").format(amount)} đ`;

export default function DemoTransferCard({ transfer }: { transfer: DemoTransfer }) {
  const [status, setStatus] = useState<"draft" | "done" | "cancelled">("draft");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [status]);

  return (
    <div ref={ref} className="panel workspace-card bill-preview" aria-label="Chuyển tiền mô phỏng">
      <div className="panel-head">
        <h4>{status === "done" ? "✓ Chuyển thành công" : status === "cancelled" ? "Đã hủy" : "Xác nhận chuyển tiền"}</h4>
        <span>Mô phỏng</span>
      </div>
      <div className="metrics">
        <div><span>Người nhận</span><strong>{transfer.recipient}</strong></div>
        <div><span>Số tiền</span><strong>{vnd(transfer.amountVnd)}</strong></div>
      </div>
      <p className="bill-help">Demo giả lập: không có tiền thật được chuyển, số dư không đổi.</p>
      {status === "draft" && (
        <div className="bill-actions">
          <button type="button" className="button-secondary" onClick={() => setStatus("cancelled")}>Hủy</button>
          <button type="button" onClick={() => setStatus("done")}>Xác nhận chuyển</button>
        </div>
      )}
    </div>
  );
}

export function DemoSplitCard({ split }: { split: NonNullable<ReturnType<typeof parseDemoSplit>> }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, []);
  return (
    <div ref={ref} className="panel workspace-card bill-preview" aria-label="Chia tiền mô phỏng">
      <div className="panel-head">
        <h4>Chia đều {vnd(split.total)}</h4>
        <span>Mô phỏng</span>
      </div>
      <ul className="bill-share-list">
        {split.shares.map((share) => <li key={share.name}><span>{share.name}</span><strong>{vnd(share.amountVnd)}</strong></li>)}
      </ul>
    </div>
  );
}
