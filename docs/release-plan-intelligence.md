# FinTwin Live — Checklist hoàn thiện kiến trúc MVP

Luồng chính là hoạch định theo mục tiêu có sẵn qua hội thoại trên dữ liệu giả lập. Dùng lại finance/optimizer B05/B06 và hợp đồng hiện hành. Tra [kiến trúc MVP](architecture.md), [các tầng backend](architecture-intelligence-layers.md) và [release gates](release-gates.md).

## Mốc đã có bằng chứng

| Mốc | Hành vi đang chạy | Điểm kiểm tra |
| --- | --- | --- |
| L1 · **Hoàn tất** | Tạo bốn bộ dữ liệu tài chính giả lập, xác định; mỗi phiên có snapshot và lịch sử riêng. Không cần thêm import/OCR. | `tests/test_mock_ledger.py` |
| L2 · **Hoàn tất demo** | Schema và migration lưu snapshot, ledger, draft/plan theo session; SQLite local và PostgreSQL integration. Backup/restore và đối soát DWH không phải gate của demo. | `tests/test_db.py`, `tests/test_postgres_schema.py`, `tests/test_postgres_dwh.py` |
| IL01 · L3 | Năm metric typed và thu/chi theo tháng. Phạm vi nguồn trả riêng cho seed và dữ liệu đã đối soát. | `tests/test_semantic_ledger.py`, `tests/test_grouped_ledger_metrics.py` |
| IL02 · L4 | Trung vị ba tháng hoàn chỉnh, cutoff, basis/seed version và backtest. Stress dùng gross outflow và giữ đúng sàn khi chia bill. | `tests/test_ledger_forecast.py`, `tests/test_forecast_risk.py` |
| IL04 · L5 | Bốn nhân vật giả lập ánh xạ tới bốn profile; chọn một nhân vật cho mỗi session. Tool planning đọc goal/horizon, reserve, ưu tiên khai báo và hint từ receipt của đúng session. | `tests/test_agent_read_tools.py`, `tests/test_personalization.py`, `services/web/src/App.test.tsx` |
| L6.1 · L7.1 | Text hỏi dữ kiện còn thiếu, so hai phương án, đổi ưu tiên, từ chối revision cũ, tạo draft, xác nhận và kiểm tra kế hoạch sau reload. | `tests/test_agent_planning.py`, Playwright Chromium qua FastAPI/Vite, [HANDOFF](../HANDOFF.md) |
| L6.2 | Workspace chia bill expanded cho 2–4 thành viên `Nhóm bạn Demo`; chọn người trả, gán người dùng từng món, preview/confirm/receipt. Đối soát vẫn là form riêng. | `tests/test_bill_splitting.py`, `services/web/src/components/BillSplitFlow.test.tsx`, `services/web/e2e/l6-workspace.spec.mjs` |
| L7.2 | WebRTC chép lời theo lượt, transcript vào API hội thoại xác định, đóng call theo quyền sở hữu và giữ text fallback. | `tests/test_realtime_routes.py`, Chromium với transport mô phỏng và API thật |

## Việc còn mở theo thứ tự

1. **Chạy lại trên bản build trình diễn.** Kiểm planning, bill và đối soát trên đúng môi trường demo. PostgreSQL local đã kiểm migration đến 0009.
2. **L7.2 — Nghiệm thu voice khi có provider và HTTPS.** Kiểm tiếng Việt, ngắt lời, stale event và xác nhận UI trên thiết bị thứ hai. Ghi số đo vào `evals/voice-results.csv`. Theo [kế hoạch AI](release-plan-ai.md) và [release gates](release-gates.md).

## Kịch bản nghiệm thu

| Kịch bản | Các bước và điều kiện đạt | Phụ trách |
| --- | --- | --- |
| Seed, quyền truy cập và DWH | Tạo hai phiên với profile khác nhau. Đối soát số dòng và số dư snapshot gốc với manifest và ledger. Thử dùng object của phiên A bằng bearer phiên B. Trên PostgreSQL, chạy đủ migration và đối chiếu `dwh.refresh()` với nguồn theo số dòng, tổng VND và session scope. | Backend/Data và QA |
| Câu hỏi chi tiêu | Hỏi chi tháng 10/2026 trong fixture standard. So tổng trả lời với `actual_expense` nguồn ledger. Bằng chứng smoke trước đây là 18.000.000 VND. Tổng nhóm bằng scalar. Kỳ vượt manifest trong chat trả thông báo thiếu dữ liệu. | Finance và QA |
| Baseline và reserve | Kiểm trung vị theo ba tháng trước cutoff và chạy lại với giao dịch từ ngày chốt trở đi. Kết quả baseline giữ nguyên. Kiểm fixture tháng có net 0 nhưng tiền ra đầu tháng làm số dư đáy 0 VND, thiếu reserve 10 VND. | Finance |
| Planning qua workspace | Dùng fixture `steady_salary`. Kiểm `collecting` hỏi goal/horizon, `comparison_ready` có hai options dùng chung forecast, revision cũ trả 409, tạo draft chưa có plan. Click confirm, replay cùng key cho cùng receipt, reload thấy đúng plan vừa lưu. | Backend/Data, Frontend và QA |
| Chia bill | Dùng expense nguồn 1.200.000 VND, phần cá nhân 225.000 VND và phải thu 975.000 VND. Kiểm từ chối tổng lệch, preview chưa ghi nghiệp vụ, confirm và replay chỉ tạo một khoản phải thu. So `cash_outflow` trước/sau và đối chiếu chênh lệch `actual_expense`. | Backend, Frontend và QA |
| Đối soát | Thêm dòng chi giả lập, kiểm planned chưa có dữ liệu. Click xác nhận, kiểm actual tăng đúng số tiền, session version tăng một lần khi replay, draft cũ không thể commit. | Backend, Frontend và QA |
| Voice và sự kiện cũ | Trên thiết bị HTTPS, chạy câu hỏi tiếng Việt, ngắt một lượt, bắt đầu lượt mới và kiểm sự kiện từ lượt cũ bị bỏ. Đọc lại kết quả từ tool và kiểm đường click confirm trên UI. | Voice/Frontend và QA |

Lệnh kiểm nhanh backend từ thư mục gốc:

```powershell
uv run --frozen --extra dev python -m pytest -q tests/test_mock_ledger.py tests/test_semantic_ledger.py tests/test_ledger_forecast.py tests/test_forecast_risk.py tests/test_agent_planning.py tests/test_bill_splitting.py
uv run --frozen --extra dev ruff check .
```

Chạy `npm run test:e2e:planning` trong `services/web` với web app đã nối backend thật. Chạy kiểm PostgreSQL trên DB test theo [hướng dẫn backend](release-plan-be.md) và ghi kết quả build dự kiến trình diễn vào [HANDOFF](../HANDOFF.md).

## Hạng mục ngoài MVP

| Hạng mục | Phần repo dùng cho MVP |
| --- | --- |
| IL03 — Import CSV/Excel, OCR và đồng bộ ngân hàng | Seed giả lập và bill có cấu trúc. Parser CSV cũ được ghi trong [codemap](codemap.md). |
| Data platform — dbt/ELT, bảng fact mới và refresh tự động | SQL theo phiên trên dữ liệu operational. DWH hiện có dùng cho QA/đối soát. |
| L4 — Huấn luyện, fine-tune, feature store, registry, phát hiện bất thường | Baseline thống kê và stress có giả định rõ trên dữ liệu giả lập. |
| L5 — Kho hồ sơ, học thói quen, merchant mapping và sở thích nâng cao | Snapshot, goals, câu hỏi theo tác vụ và hint từ receipt hiện có. |
| IL05 — MIP/CP-SAT | LP hai pha hiện có, kiểm lại VND nguyên và reserve. |

Ghi lệnh và kết quả thực tế vào [HANDOFF](../HANDOFF.md). Trạng thái release dựa trên bằng chứng của [release gates](release-gates.md).
