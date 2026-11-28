import { useState } from "react";
import type { Profile, Receipt } from "../api";
import { useProfileDraft } from "../state/profile";
import ProfileForm from "./ProfileForm";
import ProfilePreview from "./ProfilePreview";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

interface ProfileEditorProps {
  token: string | null;
  profile: Profile;
  /** F03.4: drop any UI card tied to the old snapshot once a receipt lands. */
  onCommitted: (receipt: Receipt) => void;
  /** Re-reads GET /profile and GET /plans from the server. */
  refetch: () => void;
}

/**
 * Entry point for F03's session/profile-edit slice: a collapsed summary line
 * plus a toggle into either the edit form (no pending draft) or the
 * preview/confirm card (a draft is pending). Nothing here writes to the
 * server except through `useProfileDraft`'s explicit confirm path.
 */
export default function ProfileEditor({ token, profile, onCommitted, refetch }: ProfileEditorProps) {
  const [open, setOpen] = useState(false);
  const editor = useProfileDraft(token, profile, { onCommitted, refetch });

  return (
    <section className="panel profile-editor" aria-label="Hồ sơ tài chính">
      <div className="panel-head">
        <h3>Hồ sơ của bạn</h3>
        <button type="button" className="button-secondary" onClick={() => setOpen((value) => !value)}>
          {open ? "Đóng" : "Sửa hồ sơ"}
        </button>
      </div>
      <p>
        Số dư {vnd(profile.balance_vnd)} · Sàn dự phòng {vnd(profile.reserve_vnd)} · tính đến {profile.as_of} ·
        phiên bản v{profile.version}
      </p>
      {open && editor.pendingDraft && (
        <ProfilePreview
          profile={profile}
          draft={editor.pendingDraft}
          busy={editor.confirming}
          error={editor.serverError}
          onCancel={editor.cancelDraft}
          onConfirm={() => void editor.confirmDraft()}
        />
      )}
      {open && !editor.pendingDraft && <ProfileForm editor={editor} />}
    </section>
  );
}
