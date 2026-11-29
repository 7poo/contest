# Kế hoạch demo "wow" — FinTwin Live (chia track song song, chi tiết đến mức code)

Các bước trong tài liệu này là kịch bản QA/API và acceptance, không phải danh sách nút cần đưa lên màn sản phẩm. UI không hiển thị profile, ledger hay manual F04 test controls. Deterministic text gateway và workflow hoạch định nhiều lượt đã được nghiệm thu bằng browser E2E local; structured bill hiện mới có backend/API slice, chưa có card nhập liệu trên workspace. Voice thật, OCR và public HTTPS vẫn là gate sau cùng.

> Bản này là kịch bản demo tham khảo được viết trước khi chốt kế hoạch release. Danh sách việc từ Step 1 đến release, stack, DB và điều kiện nghiệm thu mới nằm ở [`release-plan-be.md`](release-plan-be.md), [`release-plan-fe.md`](release-plan-fe.md), [`release-plan-ai.md`](release-plan-ai.md); giao diện dự kiến ở [`api-contract.md`](api-contract.md). Khi có xung đột, dùng contract và ba kế hoạch mới. Đặc biệt **không tự điền phí trả góp chưa được người dùng xác nhận**, và không dùng `PATCH /profile` để bypass draft/confirm khi phát hành.

Hôm nay 28/11/2026, hạn nộp 23:59:59 ngày 03/12/2026. Mỗi việc dưới đây có 3 phần cố định: **Làm gì / File** (chính xác sửa gì, ở đâu), và **DoD** (Definition of Done — một lệnh hoặc hành động cụ thể, và kết quả cụ thể coi là đạt). Không có mục nào chỉ ghi "làm cho giống MoMo" hay "nối API" chung chung nữa.

## 2 ràng buộc phát hiện khi đọc code thật — phải chốt trước khi code track nào

1. **`POST /tools/simulate-purchase` với `payment_type="installment"` bắt buộc có `term_months`, `total_fees_vnd`, `first_due_date`** ([finance.py:93-105](../services/api/fintwin/finance.py#L93-L105)) — thiếu 1 trong 3 sẽ trả lỗi 422. Nếu kịch bản demo có câu "trả góp 12 tháng" mà không nói tổng phí/ngày đến hạn đầu, AI sẽ phải hỏi lại giữa chừng, làm gãy mạch demo. **Quyết định ngay ở Bước 0:** hoặc (a) kịch bản có sẵn câu nói ra số phí ("phí trả góp 2 triệu, kỳ đầu ngày 1/12"), hoặc (b) AI tool tự điền mặc định hợp lý khi người dùng không nói (ví dụ `total_fees_vnd = amount_vnd * 5%`, `first_due_date` = ngày 1 của tháng sau) và nói rõ giả định đó ra miệng — đúng yêu cầu "UI must label these assumptions" trong `docs/api-contract.md`.
2. **Không có — và không được thêm — bất kỳ tool nào cho AI gọi thẳng `POST /plans/{draft_id}/confirm`.** Theo invariant "spoken confirmation is not enough", việc confirm chỉ được trigger bởi một cú chạm/click thật trên UI. AI chỉ được phép có tool tạo **draft** (`POST /plans/drafts`), không bao giờ có tool "lưu luôn".

---

## Bước 0 — Kịch bản demo đã map sẵn vào API thật (chốt trong buổi đầu)

| Câu người dùng nói | Gọi API nào | Tham số ví dụ |
| --- | --- | --- |
| "Cho tôi xem tình hình tài chính" | `POST /tools/financial-summary` (**tạo mới**, xem B1) | `{"horizon_date": "2026-12-28"}` |
| "Thử tính xem mua xe máy 40 triệu thì sao" | `POST /tools/simulate-purchase` | `{"amount_vnd": 40000000, "payment_type": "cash", "purchase_date": "2026-11-28", "horizon_date": "2027-11-28"}` |
| "Khoan, đổi thành 30 triệu thôi" | gọi lại `POST /tools/simulate-purchase` | như trên, `amount_vnd: 30000000` |
| "Thế nếu trả góp 12 tháng?" | gọi lại `POST /tools/simulate-purchase` | thêm `"payment_type":"installment","term_months":12,"total_fees_vnd":1500000,"first_due_date":"2026-12-01"` (số phí/ngày lấy theo quyết định ở mục ràng buộc #1 phía trên) |
| "Lưu phương án này" | `POST /plans/drafts` rồi (sau khi người dùng **chạm** nút xác nhận) `POST /plans/{draft_id}/confirm` | `note: "Mua xe máy trả góp 12 tháng"` |

- [ ] Điền lại bảng trên với số liệu thật nhóm bạn chọn (có thể giữ nguyên ví dụ trên nếu hợp lý)
- [ ] Bấm giờ nói thử bằng miệng cả 5 dòng trên, tổng ≤ 90 giây
- [ ] Ghi rõ chọn phương án (a) hay (b) ở ràng buộc #1

---

## Thông số thiết kế rút từ ảnh Moni (MoMo) đã lưu

Đã xem 4 ảnh (`Trợ thủ AI - Moni`: màn chat, màn chào + gợi ý, màn splash, màn trả lời dài). Quan sát bằng mắt, **cần đo lại bằng eyedropper** (DevTools → Inspect → biểu tượng ống nhỏ giọt trên ảnh, hoặc mở ảnh bằng GIMP/Paint.NET) trước khi khoá cứng vào code, vì mình chỉ ước lượng qua ảnh chứ không đo được pixel chính xác:

| Token | Quan sát | Trạng thái đo thật |
| --- | --- | --- |
| `--color-primary` (bong bóng chat người dùng, chữ "Nói", nút xác nhận) | hồng/magenta tươi đậm, vùng ước lượng `#D6007B`–`#E6007E` | [ ] chưa đo bằng eyedropper |
| `--color-bg` | trắng ngả hồng rất nhạt | [ ] chưa đo |
| `--color-heading` | đen/xám rất đậm `#1A1A1A` | [ ] chưa đo |
| `--color-body` | xám trung `#6E6E73` | [ ] chưa đo |
| `--radius-card` | ~20px (card carousel, bong bóng) | [ ] chưa đo |
| `--radius-chip` | ~16px, gần pill (chip gợi ý) | [ ] chưa đo |

Các khối UI nhận ra được từ ảnh (không mơ hồ — đây là danh sách component đóng, xem F2):
- Header: mũi tên lùi trái + tiêu đề đậm + (có khi) icon ngôi sao + 1 pill chứa 2 icon cách nhau bằng vạch dọc (tai nghe | nhà), tất cả bên phải.
- Mascot: hình tròn gradient 3 màu (hồng→tím→xanh dương) với 2 chấm trắng nhỏ làm mắt — xuất hiện ở splash (to) và cạnh câu trả lời AI (nhỏ, kèm "..." khi đang xử lý).
- Splash: nền trắng phía trên, dải hồng dạng sóng phía dưới, giữa màn là mascot to + tiêu đề + phụ đề + thanh progress hồng dạng pill.
- Màn chào: headline "Chào {tên}, Moni có thể giúp gì cho bạn?" + carousel card pastel ngang (minh hoạ + số trang "n/4" + caption) + hàng chip gợi ý cuộn ngang bên dưới, mỗi chip là rounded-rectangle trắng + emoji + chữ đen.
- Bong bóng người dùng: pill hồng đặc, chữ trắng đậm, căn phải.
- Thanh nhập liệu cố định đáy: icon hamburger đứng riêng ngoài cùng trái; thanh pill trắng chứa icon sparkle + placeholder xám "Hỏi Moni..."; bên phải thanh là chữ "Nói" (gradient hồng-tím) + icon mic tròn.

### F0 — Việc cần làm ngay với phần thiết kế
- [ ] Đo 6 token màu/bo góc ở bảng trên bằng eyedropper, ghi số hex/px thật vào bảng (thay chỗ "[ ] chưa đo")
- [x] Lưu 4 ảnh gốc vào `docs/design-ref/` trong repo: [`moni-chat-bubble.jpg`](design-ref/moni-chat-bubble.jpg), [`moni-greeting-suggestions.jpg`](design-ref/moni-greeting-suggestions.jpg), [`moni-splash.jpg`](design-ref/moni-splash.jpg), [`moni-long-answer.jpg`](design-ref/moni-long-answer.jpg)

---

## Track BACKEND (`services/api/fintwin/`)

### B1 — Endpoint `POST /tools/financial-summary`
**Làm gì:** Thêm route mới trong `services/api/fintwin/app.py`, tái dùng `SafeSpendRequest` làm body (`{"horizon_date": date}`). Trong handler: gọi lại đúng logic hiện có của `safe_to_spend()` ([finance.py:50-61](../services/api/fintwin/finance.py#L50-L61)), rồi gộp thêm `balance_vnd`, `reserve_vnd`, `as_of` lấy từ snapshot. **Không sửa `finance.py`, không thêm công thức tài chính mới** — chỉ gộp 2 lời gọi đã có thành 1 response để AI tốn ít round-trip hơn.

**DoD:**
```
curl -s -X POST http://127.0.0.1:8000/demo/session        # lấy token
curl -s -X POST http://127.0.0.1:8000/tools/financial-summary \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"horizon_date":"2026-12-28"}'
```
Với dữ liệu demo fixture, kết quả **phải khớp đúng các số này** (đã tính tay từ `demo_snapshot()`):
```json
{
  "snapshot_id": "demo-snapshot",
  "as_of": "2026-11-28",
  "balance_vnd": 35000000,
  "reserve_vnd": 15000000,
  "available_vnd": 12000000,
  "shortfall_vnd": 0,
  "minimum_balance_vnd": 27000000
}
```
Thêm 1 test trong `tests/test_api.py` assert đúng 5 số trên. Coi là xong khi `pytest -q` pass với test này.

### B2 — `POST /api/realtime/session` (cấp credential ngắn hạn cho voice)
**Làm gì:** Thêm route trong `app.py`, bắt buộc `Depends(current_session)` (bearer app token) trước khi làm gì khác. Phía trong, gọi server-side tới provider đã chọn (GPT-Live hoặc Gemini Live — theo `docs/architecture.md` mục 6) bằng API key đọc từ biến môi trường (`os.environ["..."]`, không hard-code), xin một credential/ephemeral key sống ngắn hạn, trả về cho frontend.

**Lưu ý quan trọng:** mình (Claude) không có quyền truy cập tài liệu provider mới nhất để khẳng định chính xác 100% hình dạng JSON request/response của endpoint mint-ephemeral-key hiện hành — **đọc đúng link "hướng dẫn delegation" đã dẫn trong `docs/architecture.md` mục 6 trước khi code cứng tên field**, đừng đoán theo trí nhớ.

**DoD:**
- Gọi không kèm `Authorization` → 401.
- Gọi kèm bearer hợp lệ → 200, trả về một credential (tên field theo tài liệu provider thật đọc được).
- Dùng credential đó mở được 1 kết nối WebRTC thật, nghe thấy AI trả lời ít nhất 1 câu tiếng Việt.
- API key gốc của provider không xuất hiện ở bất kỳ đâu trong response (`grep` response JSON không thấy chuỗi bắt đầu bằng tiền tố API key thật).

### B3 — Xác nhận `snapshot_id` có mặt ở mọi response tool (đã có sẵn trong code, chỉ cần test khẳng định)
**Làm gì:** Không sửa code — `safe_to_spend()` và `simulate_purchase()` đã trả `snapshot_id` sẵn ([finance.py:54](../services/api/fintwin/finance.py#L54), [finance.py:111](../services/api/fintwin/finance.py#L111)). Chỉ viết test xác nhận field này luôn có mặt, vì Track AI (mục A4) sẽ dùng nó để dựng `UiEvent`.
**DoD:** test mới trong `tests/test_api.py` gọi cả 2 endpoint, assert `"snapshot_id" in response.json()`. Pass.

### B4 — CORS cho frontend dev
**Làm gì:** Trong `create_app()`, thêm:
```python
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(CORSMiddleware, allow_origins=[os.environ.get("FINTWIN_WEB_ORIGIN", "http://localhost:5173")], allow_methods=["*"], allow_headers=["*"])
```
**DoD:** chạy frontend dev server ở `localhost:5173`, mở console trình duyệt, `fetch("http://127.0.0.1:8000/health")` trả `{"status":"ok"}` không có lỗi CORS trong console.

### B5 — Test & lint
- [ ] `uv run --frozen --extra dev python -m pytest -q` — toàn bộ pass, bao gồm test mới ở B1/B3
- [ ] `uv run --frozen --extra dev ruff check .` — không lỗi

---

## Track FRONTEND (`services/web/`, chưa tồn tại — sẽ tạo mới)

Bắt đầu được ngay, dùng mock JSON đúng shape ở B1 trong lúc chờ Backend.

### F1 — Setup dự án + design tokens
**Làm gì:** Khởi tạo `services/web/` bằng Vite + React + TypeScript (`npm create vite@latest services/web -- --template react-ts`). Tạo `services/web/src/styles/tokens.css` khai các biến đã đo ở mục "F0" (màu, bo góc).
**DoD:** `npm run dev` chạy ở `localhost:5173`, mở trang trắng không lỗi console. File `tokens.css` tồn tại, có đủ 6 biến đã liệt kê.

### F2 — 7 component cụ thể (danh sách đóng — chỉ làm đúng 7 cái này, không thêm)
Mỗi component một file trong `services/web/src/components/`:

1. **`AppHeader.tsx`** — props `{ title: string; onBack?: () => void; showStar?: boolean }`. Bố cục: mũi tên trái, title đậm giữa-trái, cụm phải gồm (tuỳ `showStar`) icon ngôi sao + pill 2-icon (tai nghe | nhà). DoD: dựng với `title="Trợ thủ AI - FinTwin"`, so khớp bố cục ảnh đã lưu ở `docs/design-ref/`.
2. **`MascotOrb.tsx`** — props `{ size: number; state: "idle" | "thinking" | "speaking" }`. Hình tròn `background: conic-gradient` hoặc `radial-gradient` 3 màu + 2 chấm trắng nhỏ "mắt". DoD: ở `state="thinking"` có animation xoay/nhấp nháy nhẹ khác với `idle`.
3. **`SplashLoader.tsx`** — full-screen, nền trắng phía trên + SVG/clip-path dải hồng hình sóng phía dưới, giữa màn: `MascotOrb` to + tiêu đề + phụ đề + thanh progress pill hồng. DoD: hiện đúng ~1.5s rồi tự chuyển sang màn chính (dùng `setTimeout`/trạng thái loading thật khi đang mint session ở B2).
4. **`GreetingHero.tsx`** — headline "Chào bạn, FinTwin có thể giúp gì?" + carousel ngang (card pastel + số trang "n/4" + caption) + hàng chip gợi ý cuộn ngang. DoD: tối thiểu 3 chip gợi ý đúng với 3 câu đầu trong kịch bản Bước 0.
5. **`ChatBubbleUser.tsx`** — props `{ text: string }`. Pill hồng đặc (`var(--color-primary)`), chữ trắng đậm, căn phải, `max-width: 80%`.
6. **`ChatBubbleAssistant.tsx`** — props `{ children: ReactNode }` (nhúng component Dynamic Workspace bên trong). `MascotOrb` nhỏ bên trái + nội dung bên phải.
7. **`VoiceInputBar.tsx`** — props `{ onSubmitText: (t: string) => void; onMicToggle: () => void; isListening: boolean }`. Thanh pill trắng cố định đáy: icon sparkle trong input + placeholder "Hỏi FinTwin...", nút "Nói" (text gradient) + icon mic tròn bên phải, icon hamburger đứng riêng ngoài cùng trái. DoD: gõ text + Enter gọi đúng `onSubmitText`; bấm mic gọi đúng `onMicToggle`.

### F3 — Dynamic Workspace + Component Registry
**Làm gì:** Tạo `services/web/src/components/workspace/registry.ts`:
```ts
export const WORKSPACE_REGISTRY = {
  "ui.cashflow": FinancialSummaryCard,   // nhận đúng shape response của B1
  "ui.comparison": ScenarioChart,        // nhận đúng shape response của /tools/simulate-purchase
  "ui.draft": DraftCard,                 // nhận đúng shape response của /plans/drafts
  "plan.committed": PlanCommittedCard,   // nhận đúng shape response của /plans/{id}/confirm
  "tool.failed": ToolFailedCard,
} as const;
```
Đúng 1-1 với allowlist trong `docs/api-contract.md`. Mỗi component nhận thẳng JSON thật của endpoint tương ứng làm props, không transform tên field.

**DoD:** render `FinancialSummaryCard` với đúng JSON mẫu ở B1 (`balance_vnd: 35000000, ...`), màn hình hiển thị đúng 4 số, định dạng tiền Việt (`35.000.000 đ`, có dấu chấm phân cách nghìn + "đ").

### F4 — Luồng xác nhận & lưu kế hoạch
**Làm gì:** Khi nhận `ui.draft` event, hiện `DraftCard` kèm 1 nút "Xác nhận lưu". Lúc tạo draft, sinh 1 `idempotencyKey = crypto.randomUUID()` và giữ nguyên trong state (kể cả nếu người dùng bấm lại do mất mạng). Bấm nút gọi:
```ts
fetch(`${API}/plans/${draftId}/confirm`, {
  method: "POST",
  headers: { Authorization: `Bearer ${token}`, "Idempotency-Key": idempotencyKey },
});
```
**DoD:** bấm nút 2 lần liên tiếp (double-click) → `GET /plans` chỉ trả về **đúng 1** phần tử cho draft đó (không tạo 2 plan trùng).

### F5 — Responsive mobile-first
**DoD:** mở DevTools responsive mode ở 375×812, không có phần tử nào bị cắt/tràn ngang; nút mic và nút xác nhận có vùng chạm ≥ 44×44px (chuẩn tối thiểu accessibility).

---

## Track AI / VOICE

### A1 — Spike kết nối tối thiểu
**Làm gì:** Dựng kết nối WebRTC/realtime tối thiểu bằng key tạm (sandbox/dev key cá nhân, chưa cần B2), chạy VAD mặc định của provider.
**DoD:** nói "xin chào" bằng tiếng Việt, nhận được phản hồi thoại tiếng Việt; ghi lại số giây từ lúc dứt câu đến lúc có audio đầu tiên (không cần đạt mốc, chỉ cần đo và ghi số thật vào `evals/voice-results.csv`).

### A2 — Tool schema minh họa (allowlist hiện hành nằm ở release-plan-ai)

JSON dưới đây là bản phác thảo cũ và chưa đủ bộ tool hiện tại. Khi làm agent, dùng allowlist 6 tool trong `docs/release-plan-ai.md` A03, gồm `get_financial_profile` không có tham số; backend tự suy session từ bearer, không cho model truyền profile/session ID.
```json
[
  {
    "type": "function", "name": "get_financial_summary",
    "description": "Lấy tổng quan tài chính: số dư, hạn mức dự trữ, số tiền an toàn có thể chi trong khoảng thời gian tới.",
    "parameters": {"type": "object", "properties": {"horizon_date": {"type": "string", "format": "date"}}, "required": []}
  },
  {
    "type": "function", "name": "simulate_purchase",
    "description": "Mô phỏng tác động dòng tiền của một khoản mua trả thẳng, trả góp hoặc trì hoãn.",
    "parameters": {"type": "object", "properties": {
      "amount_vnd": {"type": "integer"}, "payment_type": {"type": "string", "enum": ["cash", "installment", "defer"]},
      "purchase_date": {"type": "string", "format": "date"}, "horizon_date": {"type": "string", "format": "date"},
      "term_months": {"type": "integer"}, "total_fees_vnd": {"type": "integer"}, "first_due_date": {"type": "string", "format": "date"}
    }, "required": ["amount_vnd", "payment_type", "purchase_date", "horizon_date"]}
  },
  {
    "type": "function", "name": "create_plan_draft",
    "description": "Tạo một đề xuất kế hoạch đang CHỜ xác nhận, CHƯA lưu chính thức. Không bao giờ coi đây là đã lưu.",
    "parameters": {"type": "object", "properties": {"...": "giống simulate_purchase, cộng note: string"}, "required": ["amount_vnd", "payment_type", "purchase_date", "horizon_date"]}
  }
]
```
**DoD:** danh sách tool gửi lên provider **không chứa** bất kỳ tool nào gọi tới `/plans/{draft_id}/confirm` (kiểm tra lại đúng ràng buộc #2 ở đầu file). Test model tự chọn đúng tool với ít nhất 3 cách diễn đạt khác nhau cho cùng 1 ý định (ví dụ "tôi còn bao nhiêu tiền", "tình hình tài chính tôi sao rồi" đều gọi `get_financial_summary`).

### A3 — Nối thật vào Backend
**← chờ B2.** Thay key tạm bằng credential lấy từ `POST /api/realtime/session`.
**DoD:** nói "cho tôi xem tình hình tài chính" bằng giọng thật → mở tab Network, thấy request `POST /tools/financial-summary` thật được gửi kèm `Authorization: Bearer ...` hợp lệ, UI hiển thị đúng 5 số đã tính ở B1.

### A4 — Chống stale khi ngắt lời (port `events.py` sang TypeScript)
**Làm gì:** Tạo `services/web/src/hooks/useEventReducer.ts`, port chính xác logic `accept_event()` ([events.py:20-29](../services/api/fintwin/events.py#L20-L29)):
```ts
function acceptEvent(event: UiEvent, state: { sessionId: string; activeTurn: number; snapshotId: string }): boolean {
  return event.schemaVersion === 1
    && ALLOWED_TYPES.has(event.type)
    && event.sessionId === state.sessionId
    && event.turnId === state.activeTurn
    && event.snapshotId === state.snapshotId;
}
```
`activeTurn` tăng mỗi khi provider báo "người dùng bắt đầu nói" (turn mới); `snapshotId` lấy từ field `snapshot_id` mà Backend đã trả (B3).
**DoD:** thêm `setTimeout` giả lập độ trễ vào 1 trong 2 lần gọi `simulate_purchase` để ép race condition (gọi 40 triệu chậm, 30 triệu nhanh) → UI cuối cùng hiển thị đúng kết quả 30 triệu, không bị kết quả 40 triệu "đến muộn" ghi đè.

### A5 — Fallback text
**DoD:** từ chối quyền micro trong trình duyệt (chặn permission) → vẫn gõ được câu trong `VoiceInputBar`, Enter → Dynamic Workspace vẫn cập nhật đúng y như khi dùng giọng nói, qua đúng cùng 3 tool ở A2.

---

## Sync point

| Sync | Điều kiện | Ai chờ |
| --- | --- | --- |
| 1 | Bước 0 + 2 ràng buộc đã chốt | Cả 3 track |
| 2 | B2 xong | A3 |
| 3 | B1 xong | F3 (đổi mock → gọi thật) |
| 4 | B3 xong | A4 (cần `snapshot_id` thật, không phải mock) |
| 5 | B1–B5, F1–F5, A1–A5 xong | Track hội tụ |

Một mình thì ưu tiên B1, B2 trước (2 track kia đang chờ), F1/F2 và A1/A2 làm song song ngay vì không phụ thuộc gì.

---

## Track HỘI TỤ — Diễn tập & quay demo

- [ ] Chạy đúng kịch bản Bước 0 liên tiếp 3 lần, mỗi lần ghi lại: có lỗi gì, độ trễ từng bước (giây)
- [ ] Thử 2 câu hỏi lệch kịch bản (ví dụ "tôi dư bao nhiêu mỗi tháng"), xác nhận AI vẫn gọi đúng tool thay vì trả lời bừa
- [ ] Quay ≥ 2 take trên thiết bị thứ hai qua HTTPS thật
- [ ] Chuẩn bị 1 video quay sẵn làm backup nếu trình diễn trực tiếp lỗi mạng/mic
- [ ] Ghi chú thuyết trình: phần nào là số liệu demo cố định (`demo_snapshot`), phần nào tính toán thật qua API — không claim nhầm với giám khảo

---

## Theo dõi tiến độ

Đóng xong mỗi track/sync point → thêm 1 dòng vào `HANDOFF.md`: đã làm gì, lệnh test/lint đã chạy + kết quả, còn thiếu/vướng gì, đang chặn track nào ở sync point nào.
