import type { Profile } from "../api";
import type { PendingProfileDraft } from "../state/profile";
import { diffProfile } from "../state/profile";
import DraftConfirmBar from "./DraftConfirmBar";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

interface ProfilePreviewProps {
  profile: Profile;
  draft: PendingProfileDraft;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * Shows the draft's server-computed preview and the diff against the
 * currently-loaded profile (F03.3: "hiển thị preview và thay đổi dự kiến").
 * Every number here comes straight from the draft response or the loaded
 * profile — nothing is recomputed client-side. Only a tap on the "Xác nhận"
 * button inside DraftConfirmBar calls confirm; "Hủy" never writes anything.
 */
export default function ProfilePreview({ profile, draft, busy, error, onCancel, onConfirm }: ProfilePreviewProps) {
  const diff = diffProfile(profile, draft.preview);
  const hasChange =
    diff.balance !== null ||
    diff.reserve !== null ||
    diff.asOf !== null ||
    diff.itemsAdded.length > 0 ||
    diff.itemsRemoved.length > 0 ||
    diff.goalsAdded.length > 0 ||
    diff.goalsRemoved.length > 0;

  return (
    <div className="panel profile-preview" aria-labelledby="profile-preview-title">
      <div className="panel-head">
        <h3 id="profile-preview-title">Xem trước thay đổi hồ sơ</h3>
        <span className="demo-badge">
          nền snapshot {draft.baseSnapshotId.slice(0, 8)}… · v{draft.baseVersion}
        </span>
      </div>

      {!hasChange && <p>Không có thay đổi nào so với hồ sơ hiện tại.</p>}

      {diff.balance && (
        <p>
          Số dư: {vnd(diff.balance.from)} → <strong>{vnd(diff.balance.to)}</strong>
        </p>
      )}
      {diff.reserve && (
        <p>
          Sàn dự phòng: {vnd(diff.reserve.from)} → <strong>{vnd(diff.reserve.to)}</strong>
        </p>
      )}
      {diff.asOf && (
        <p>
          Ngày hồ sơ: {diff.asOf.from} → <strong>{diff.asOf.to}</strong>
        </p>
      )}

      {diff.itemsAdded.length > 0 && (
        <div>
          <strong>Khoản thu/chi mới ({diff.itemsAdded.length}):</strong>
          <ul>
            {diff.itemsAdded.map((item, index) => (
              <li key={"add-item-" + index}>
                {item.kind === "income" ? "+" : "-"}
                {vnd(item.amount_vnd)} · {item.label} · {item.due_date}
                {item.recurrence === "monthly" && " · hàng tháng"}
              </li>
            ))}
          </ul>
        </div>
      )}
      {diff.itemsRemoved.length > 0 && (
        <div>
          <strong>Khoản thu/chi bị xóa ({diff.itemsRemoved.length}):</strong>
          <ul>
            {diff.itemsRemoved.map((item, index) => (
              <li key={"rm-item-" + index}>
                {item.kind === "income" ? "+" : "-"}
                {vnd(item.amount_vnd)} · {item.label} · {item.due_date}
              </li>
            ))}
          </ul>
        </div>
      )}
      {diff.goalsAdded.length > 0 && (
        <div>
          <strong>Mục tiêu mới ({diff.goalsAdded.length}):</strong>
          <ul>
            {diff.goalsAdded.map((goal, index) => (
              <li key={"add-goal-" + index}>
                {goal.name} · {vnd(goal.funded_vnd)}/{vnd(goal.target_vnd)} · hạn {goal.deadline}
              </li>
            ))}
          </ul>
        </div>
      )}
      {diff.goalsRemoved.length > 0 && (
        <div>
          <strong>Mục tiêu bị xóa ({diff.goalsRemoved.length}):</strong>
          <ul>
            {diff.goalsRemoved.map((goal, index) => (
              <li key={"rm-goal-" + index}>{goal.name}</li>
            ))}
          </ul>
        </div>
      )}

      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <DraftConfirmBar busy={busy} onCancel={onCancel} onConfirm={onConfirm} />
    </div>
  );
}
