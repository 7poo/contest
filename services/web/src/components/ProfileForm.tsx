import type { CashflowItemInput, GoalInput } from "../api";
import type { ProfileEditorState } from "../state/profile";

/**
 * Edits balance, reserve, dated/recurring cashflow items and goals (F03.2).
 * Money stays integer VND and dates stay `YYYY-MM-DD` throughout — number
 * inputs are parsed with `Number(...)` at the point of entry rather than
 * kept as free-text strings, so the draft request body is always built from
 * real numbers, never a numeric string the backend's `strict=True` fields
 * would reject. Client-side errors (`editor.clientErrors`) only *guide* the
 * user; the backend remains the real trust boundary (AGENTS.md).
 */
export default function ProfileForm({ editor }: { editor: ProfileEditorState }) {
  const { form, setForm, clientErrors, submitting, serverError, submitDraft, resetForm } = editor;

  function updateItem(index: number, patch: Partial<CashflowItemInput>) {
    setForm((prev) => ({ ...prev, items: prev.items.map((item, i) => (i === index ? { ...item, ...patch } : item)) }));
  }
  function addItem() {
    setForm((prev) => ({
      ...prev,
      items: [
        ...prev.items,
        { kind: "expense", amount_vnd: 0, due_date: prev.as_of, label: "", recurrence: "none", essential: false },
      ],
    }));
  }
  function removeItem(index: number) {
    setForm((prev) => ({ ...prev, items: prev.items.filter((_, i) => i !== index) }));
  }

  function updateGoal(index: number, patch: Partial<GoalInput>) {
    setForm((prev) => ({ ...prev, goals: prev.goals.map((goal, i) => (i === index ? { ...goal, ...patch } : goal)) }));
  }
  function addGoal() {
    setForm((prev) => ({
      ...prev,
      goals: [...prev.goals, { name: "", target_vnd: 0, funded_vnd: 0, deadline: prev.as_of, priority: 3, hard_deadline: false }],
    }));
  }
  function removeGoal(index: number) {
    setForm((prev) => ({ ...prev, goals: prev.goals.filter((_, i) => i !== index) }));
  }

  return (
    <form
      className="panel profile-form"
      aria-labelledby="profile-form-title"
      onSubmit={(event) => {
        event.preventDefault();
        void submitDraft();
      }}
    >
      <div className="panel-head">
        <h3 id="profile-form-title">Sửa hồ sơ tài chính</h3>
      </div>

      <label className="form-field">
        <span>Số dư hiện tại (VND)</span>
        <input
          type="number"
          min={0}
          step={1}
          value={form.balance_vnd}
          onChange={(event) => setForm((prev) => ({ ...prev, balance_vnd: Number(event.target.value) }))}
        />
      </label>
      <label className="form-field">
        <span>Sàn dự phòng (VND)</span>
        <input
          type="number"
          min={0}
          step={1}
          value={form.reserve_vnd}
          onChange={(event) => setForm((prev) => ({ ...prev, reserve_vnd: Number(event.target.value) }))}
        />
      </label>
      <label className="form-field">
        <span>Ngày hồ sơ (as_of)</span>
        <input
          type="date"
          value={form.as_of}
          onChange={(event) => setForm((prev) => ({ ...prev, as_of: event.target.value }))}
        />
      </label>

      <fieldset className="form-section">
        <legend>Khoản thu/chi theo ngày hoặc định kỳ</legend>
        {form.items.map((item, index) => (
          <div className="form-row" key={index}>
            <select
              aria-label={`Loại khoản ${index + 1}`}
              value={item.kind}
              onChange={(event) => updateItem(index, { kind: event.target.value as CashflowItemInput["kind"] })}
            >
              <option value="income">Thu</option>
              <option value="expense">Chi</option>
            </select>
            <input
              type="number"
              min={0}
              step={1}
              aria-label={`Số tiền khoản ${index + 1}`}
              value={item.amount_vnd}
              onChange={(event) => updateItem(index, { amount_vnd: Number(event.target.value) })}
            />
            <input
              type="date"
              aria-label={`Ngày đến hạn khoản ${index + 1}`}
              value={item.due_date}
              onChange={(event) => updateItem(index, { due_date: event.target.value })}
            />
            <input
              type="text"
              aria-label={`Tên khoản ${index + 1}`}
              placeholder="Tên khoản"
              value={item.label}
              onChange={(event) => updateItem(index, { label: event.target.value })}
            />
            <select
              aria-label={`Lặp định kỳ khoản ${index + 1}`}
              value={item.recurrence ?? "none"}
              onChange={(event) =>
                updateItem(index, { recurrence: event.target.value as CashflowItemInput["recurrence"] })
              }
            >
              <option value="none">Một lần</option>
              <option value="monthly">Hàng tháng</option>
            </select>
            <label className="form-checkbox">
              <input
                type="checkbox"
                checked={item.essential ?? false}
                onChange={(event) => updateItem(index, { essential: event.target.checked })}
              />
              Thiết yếu
            </label>
            <button type="button" className="button-secondary" onClick={() => removeItem(index)} aria-label={`Xóa khoản ${index + 1}`}>
              Xóa
            </button>
          </div>
        ))}
        <button type="button" className="button-secondary" onClick={addItem}>
          + Thêm khoản thu/chi
        </button>
      </fieldset>

      <fieldset className="form-section">
        <legend>Mục tiêu tài chính</legend>
        {form.goals.map((goal, index) => (
          <div className="form-row" key={index}>
            <input
              type="text"
              aria-label={`Tên mục tiêu ${index + 1}`}
              placeholder="Tên mục tiêu"
              value={goal.name}
              onChange={(event) => updateGoal(index, { name: event.target.value })}
            />
            <input
              type="number"
              min={0}
              step={1}
              aria-label={`Số tiền mục tiêu ${index + 1}`}
              value={goal.target_vnd}
              onChange={(event) => updateGoal(index, { target_vnd: Number(event.target.value) })}
            />
            <input
              type="number"
              min={0}
              step={1}
              aria-label={`Đã có cho mục tiêu ${index + 1}`}
              value={goal.funded_vnd}
              onChange={(event) => updateGoal(index, { funded_vnd: Number(event.target.value) })}
            />
            <input
              type="date"
              aria-label={`Hạn chót mục tiêu ${index + 1}`}
              value={goal.deadline}
              onChange={(event) => updateGoal(index, { deadline: event.target.value })}
            />
            <select
              aria-label={`Độ ưu tiên mục tiêu ${index + 1}`}
              value={goal.priority}
              onChange={(event) => updateGoal(index, { priority: Number(event.target.value) as GoalInput["priority"] })}
            >
              {[1, 2, 3, 4, 5].map((priority) => (
                <option key={priority} value={priority}>
                  Ưu tiên {priority}
                </option>
              ))}
            </select>
            <label className="form-checkbox">
              <input
                type="checkbox"
                checked={goal.hard_deadline ?? false}
                onChange={(event) => updateGoal(index, { hard_deadline: event.target.checked })}
              />
              Hạn cứng
            </label>
            <button type="button" className="button-secondary" onClick={() => removeGoal(index)} aria-label={`Xóa mục tiêu ${index + 1}`}>
              Xóa
            </button>
          </div>
        ))}
        <button type="button" className="button-secondary" onClick={addGoal}>
          + Thêm mục tiêu
        </button>
      </fieldset>

      {clientErrors.length > 0 && (
        <ul className="error" role="alert">
          {clientErrors.map((message, index) => (
            <li key={index}>{message}</li>
          ))}
        </ul>
      )}
      {serverError && (
        <p role="alert" className="error">
          {serverError}
        </p>
      )}

      <div className="action-panel-buttons">
        <button type="button" className="button-secondary" onClick={resetForm} disabled={submitting}>
          Hoàn tác
        </button>
        <button type="submit" disabled={submitting || clientErrors.length > 0} aria-busy={submitting}>
          {submitting ? "Đang tạo bản nháp…" : "Xem trước thay đổi"}
        </button>
      </div>
    </form>
  );
}
