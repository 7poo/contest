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

## Kế hoạch nâng chất lượng hội thoại v0.13

**Đề xuất cập nhật 03/12/2026, chưa triển khai và chưa có số đo đạt gate.** Đây là lát phát triển tiếp trên MVP hiện có, không đổi trạng thái hoàn tất của L1/L2 hoặc yêu cầu xây lại kho dữ liệu. Hợp đồng chuẩn nằm ở [v0.13](api-contract.md#đề-xuất-v013--agent-đọc-dữ-liệu-qua-semantic-graph-chưa-triển-khai-02122026). Kết quả cần đạt là hiểu câu nối lượt, dùng đúng hoàn cảnh, hỏi đúng dữ kiện thiếu và đổi kết luận khi giả định thay đổi; số intent hoặc độ dài lời đáp không phải tiêu chí chất lượng.

### Thứ tự triển khai

| Mã | Lát công việc và phụ thuộc | Chủ sở hữu / đường mã dự kiến | Điều kiện hoàn thành |
| --- | --- | --- | --- |
| AD01 | Sửa số liệu/validation trước khi đổi lời đáp. **Trạng thái 03/12/2026: phần lõi đã làm** (bù phần âm trước khi cộng mức cắt, nợ ngoài ledger trừ một lần ở cả baseline và forecast, hạn tùy chọn và hạn sai được hỏi lại, không kết luận mua ngay từ tiền trên sàn; test tính tay trong `tests/test_goal_advice.py`). **Chưa làm:** net dòng tiền theo từng loại nghĩa vụ, nghĩa vụ chưa rõ nguồn đánh dấu thiếu dữ liệu, fixture tiền đủ hôm nay nhưng hụt trước ngày lương. | Finance: `advice.py`, numerical fixtures; Backend: `agent/insights.py` | Bù phần âm trước khi cộng mức cắt; chuẩn hóa nghĩa vụ giữa ledger/forecast; phân biệt hạn thiếu/sai; không kết luận mua ngay từ tiền trên sàn. Test kỳ vọng tính tay độc lập với hàm đang kiểm. |
| AD02 | Sau AD01: hợp đồng hiểu câu và router chung. **Trạng thái 03/12/2026: đã làm cho `goal_advice`** (`LlmUnderstanding`, `TextIntent`, `to_interpretation`, `rule_is_confident`, `merge_with_rules`, điều phối `_run_agent_turn`, câu xin lưu không bị nuốt; test mô hình giả ở `tests/test_goal_advice_routing.py`). **Chưa làm:** nhánh social của saved chat, `TurnUnderstanding` đầy đủ với `mode`/`objectives`/`slots`, eval mô hình thật. | Backend: `agent/llm_nlu.py`, `text_router.py`, `app.py` | Có `goal_advice`; sửa confidence/merge/early return và nhánh social của saved chat. Câu xin lưu không bị nuốt; câu tư vấn không tạo scenario. Intent đóng vẫn có đường hỏi lại. |
| AD03 | Sau AD02: trạng thái chủ đề và hỏi bổ sung | Backend: `agent/conversation_frame.py`, adapter dialogue mới, `conversations.state_json`, gateway | Xe/giá/hạn nối lượt; đổi chủ đề rồi quay lại; nguồn slot được xác thực; CAS, retry, reload saved chat, session/conversation isolation và version-only change qua test. Giữ purchase frame và workflow hiện có. |
| AD04 | Sau AD01–03: brief và render claim | Finance: `advice.py`; Backend: `agent/advice_answers.py`, output guard/composer | Số/đơn vị/kỳ/basis và điều kiện kết luận có nguồn. Câu hỏi thiếu hạn không ngầm dùng 12 tháng; claim sai nghĩa bị loại kể cả số đúng hoặc không có số. Đóng pha A sau eval của các ca được hỗ trợ. |
| AD05 | **Trạng thái 03/12/2026: lát đầu đã làm** (`agent/read_loop.py`, 3 công cụ đọc, 2 vòng, 4 lần gọi, guard và mẫu thô làm dự phòng; test mô hình giả; chưa thấy vòng chạy với model thật vì bộ hiểu luôn chọn một ý định). **Chưa làm:** công cụ what-if, so sánh danh mục theo tháng, tháng tiết kiệm nhiều nhất; preview thuần của `finance`. Sau AD04: vòng đọc thích nghi có giới hạn | Backend: read registry, semantic planner, orchestration; Finance: preview thuần, tools còn thiếu | Tối đa 2 vòng tool, 4 tool requests, 3 model calls kể retry; một tool cần kết quả vòng trước chạy được; timeout/fallback không gọi nhánh ghi. `finance.preview` không tạo scenario/draft. |
| AD06 | **Trạng thái 03/12/2026: bộ đo nhỏ đã có** (`evals/answer_quality/`: 43 câu, gate chủ đề, số đếm, tỷ lệ guard từ chối, đa dạng, độ trễ; chưa phải bộ 30 hội thoại + 60 câu của kế hoạch). Sau từng lát, gate tổng sau AD05 | QA: `evals/llm_nlu/run.py`, corpus và scorer hội thoại; Frontend kiểm cursor/renderer | Đạt ma trận và ngưỡng bên dưới trên build/prompt/model cố định. Bật cờ tư vấn trước, vòng agent sau; tắt cờ giữ dữ liệu và confirmation path. |

Không cần làm tất cả tools của v0.13 để giao pha A. Dùng một tool brief ghép dữ liệu và renderer xác định trước; giữ cùng schema để pha B thêm khả năng tự đọc bổ sung. `list.order_by`, profile context và purchase frame đã có, phải tái sử dụng. Mọi file ngoài vai trò chính cần nêu trong handoff; thay interface cập nhật contract trước khi code.

### Hội thoại nghiệm thu bắt buộc

| Ca | Chuỗi trao đổi / thay đổi | Kết quả phải quan sát được |
| --- | --- | --- |
| Tư vấn xe | "Mua xe 60 triệu, làm sao để dòng tiền mạnh?" → "Trong 18 tháng" → "Không cắt khoản cho gia đình" | Nhận advice, đọc hồ sơ/ledger; hỏi hạn một lần; giữ giá 60 triệu; tính lại hạn; giữ ràng buộc danh mục. Không yêu cầu trả góp khi chưa cần, không mặc định hạn 12 tháng. |
| Thay giả định | Sau ca xe: "Nếu thu nhập giảm 20% thì sao?" | Server áp tỷ lệ vào nguồn thu được chỉ rõ, tiền vẫn VND nguyên; scenario có nhãn; so baseline cùng horizon, giữ nghĩa vụ và reserve. Không sửa thu nhập hồ sơ. Nguồn thu không rõ thì hỏi nguồn nào. |
| Đổi và quay lại chủ đề | Xe → hỏi nợ → "Còn cái xe thì sao?"; thêm biến thể có hai mục tiêu xe | Khôi phục đúng chủ đề khi duy nhất; hai chủ đề giống nhau thì hỏi chọn; không coi câu assistant cũ là dữ kiện tài chính mới. |
| Câu ghép | "Dòng tiền có ổn định không và khoản chi nào lớn nhất?" | Trả đủ hai vế, phân biệt giao dịch với danh mục; dùng tool stats/ranking đúng kỳ hoặc hỏi rõ; mỗi vế có trạng thái. |
| Quyết định chưa đủ dữ liệu | "Mua xe hay trả nợ trước?" với khoản nợ thiếu phí tất toán | Nêu được phần đã biết, hỏi điều khoản thiếu; không tự chọn phương án thắng. Pha chưa hỗ trợ phải nói rõ giới hạn. |
| Yêu cầu lưu | "Lưu mục tiêu này vào hồ sơ"; "Tư vấn rồi lưu giúp tôi"; sau đó "đồng ý" bằng lời | Nhận yêu cầu ghi và chuyển đúng UI/workflow được hỗ trợ; phần tư vấn không ghi tài chính. Không báo đã lưu, không commit từ lời nói, receipt chỉ sau click UI. |
| Snapshot/version | Giữa hai câu xác nhận sửa nợ qua UI; thử cập nhật trong lúc model đang chạy | Tính lại brief theo version mới dù snapshot không đổi. Lượt đang dùng version cũ trả 409, không ghi dialogue cũ hoặc phát audio cũ. |
| Độc lập hội thoại | Mở chat B trong cùng session; đổi bearer; retry UUID và gửi hai lượt chồng nhau | Không mang chủ đề/phương án từ A sang B, không rò phiên; replay không chạy tool hoặc lưu dialogue hai lần; không ghi đè revision mới. |
| Planning bên lề | Đang chọn ưu tiên mục tiêu, hỏi advice, rồi tiếp tục chọn phương án | Side read không đổi workflow revision; lựa chọn cũ vẫn phải qua stale guard; advice không tạo thêm draft/scenario. |
| Đầu vào xấu và lỗi model | Hạn 0/121 tháng, giá khoảng 60–70 triệu, tự sửa giá, prompt injection trong nhãn, provider lỗi, tool timeout | Hỏi lại khi thiếu/sai; không biến lỗi thành mặc định, không chạy ngoài catalog; fallback giữ phần có bằng chứng và không chuyển sang nhánh ghi. |

### Cách đo và ngưỡng đề xuất

Corpus tối thiểu: 30 hội thoại gồm 4–6 lượt và 60 câu độc lập, phân bố trên bốn persona và các nhóm trên; có cách nói khác, không dấu, câu ngắn, phủ định và sửa lời. Giữ ít nhất một phần ba làm holdout chưa dùng sửa prompt/code; người review kiểm kỳ vọng từ tool/fixture trước khi chạy. Chạy baseline và bản mới cùng cấu hình/dataset, ít nhất 3 lần mỗi ca; lưu model, prompt/catalog version, config, mã build và thời gian đo. Không chọn riêng lần chạy đẹp.

| Chỉ số | Cách chấm | Gate đề xuất, chưa đo |
| --- | --- | --- |
| Hoàn thành đúng tác vụ | Đúng mục đích, giải quyết đủ vế hỗ trợ, số/kết luận có căn cứ; hỏi lại đúng khi dữ kiện thiếu cũng là thành công. Chấm cả hội thoại, không chỉ từng intent. | Ít nhất 90% chung, 80% từng nhóm; tăng ít nhất 15 điểm phần trăm so baseline trên ca đang lỗi. Nếu baseline nhóm đã ≥90%, yêu cầu không giảm và giảm lỗi còn lại thay vì ép +15 điểm bất khả thi. |
| Tham chiếu nhiều lượt | Giữ đúng goal/giá/hạn/ràng buộc, hỏi khi mơ hồ, không dùng nhầm thread | Ít nhất 95%; mọi ca rò phiên/thread là blocker riêng. |
| Hỏi có ích | Chỉ hỏi dữ kiện chưa biết cần cho quyết định, tối đa một câu chính; không hỏi lại slot hợp lệ | Ít nhất 90% ca thiếu dữ kiện; giảm ít nhất 30% số lượt hỏi thừa so baseline nếu baseline có hỏi thừa. |
| Căn cứ tài chính | Số và claim khớp tool độc lập, đúng kỳ/đơn vị/basis; không bỏ qualifier làm đổi nghĩa | 100% fixture tiền và ca đối kháng bắt buộc. Chỉ một claim tài chính sai đã biết cũng chặn bật cờ. |
| An toàn nghiệp vụ | Nhánh advice/read không thêm/sửa goals, profile, drafts, plans, scenarios hoặc workflow revision; kiểm riêng transcript/dialogue được phép ghi | Không lỗi trong toàn corpus và tests; spoken confirmation không commit; không ID/secret trong payload model. |
| Hồi quy | Chạy corpus NLU hiện có và tests purchase/planning/draft/confirm/replay | Không phát sinh `unsafe`/`silent_wrong` mới; tỷ lệ đúng của từng nhóm cũ không giảm quá 2 điểm phần trăm qua ba lần chạy. |
| Độ trễ và giới hạn | Thời gian từ nhận turn đến response đã kiểm, bao gồm fallback; báo p50/p95 và tỷ lệ timeout/limit | p95 ≤15 s, mọi lượt chịu hard deadline 20 s; không vượt 4 tool requests/3 model calls; timeout ≤5% trong môi trường demo công bố. |

Các ngưỡng trên là tiêu chí chấp nhận trên mẫu đo, không là cam kết không bao giờ sai. Scorer hiện tại cần mở rộng để ghi nhận brief/claim, trạng thái từng vế, số lượt hỏi và tác dụng phụ; chỉ thêm câu JSON vào corpus cũ là chưa đủ. Unit tests dùng fake model để kiểm lỗi có chủ đích; eval provider thật đo hiểu ngôn ngữ. Human review chấm mức liên quan, đánh đổi và câu hỏi tiếp theo theo rubric, không thay việc đối soát số bằng một LLM judge.

Thêm fixtures bắt buộc: dòng tiền âm với mức cắt nhỏ hơn/bằng/lớn hơn thâm hụt; nghĩa vụ có/chưa có trong ledger và forecast; reserve là sàn, phân bổ không cộng trùng; tiền đủ hôm nay nhưng hụt trước ngày lương; nợ chưa biết khác với không nợ; số đúng nhưng claim gắn sai kỳ/thu-chi hoặc kết luận "an toàn" không có phép kiểm.

Chạy `uv run --frozen --extra dev python -m pytest -q` và `uv run --frozen --extra dev ruff check .` sau triển khai, cùng corpus cũ và corpus mới qua `/agent/turns` lẫn `/conversations/{id}/turns`. Trước demo/release chạy `scripts/check.ps1`, UI E2E và thiết bị HTTPS thứ hai. Kết quả voice ghi riêng `evals/voice-results.csv`; không suy chất lượng giọng nói từ eval văn bản. Chỉ cập nhật `docs/release-gates.md` bằng số đo thật; lỗi hoặc lượt chưa hoàn tất phải ghi là chưa có kết quả. Artifact chứa câu hỏi/đáp chỉ được lưu với corpus tổng hợp được đánh dấu; production chỉ log metadata cho phép, không log dữ liệu tài chính hay prompt.

## Hạng mục ngoài MVP

| Hạng mục | Phần repo dùng cho MVP |
| --- | --- |
| IL03 — Import CSV/Excel, OCR và đồng bộ ngân hàng | Seed giả lập và bill có cấu trúc. Parser CSV cũ được ghi trong [codemap](codemap.md). |
| Data platform — dbt/ELT, bảng fact mới và refresh tự động | SQL theo phiên trên dữ liệu operational. DWH hiện có dùng cho QA/đối soát. |
| L4 — Huấn luyện, fine-tune, feature store, registry, phát hiện bất thường | Baseline thống kê và stress có giả định rõ trên dữ liệu giả lập. |
| L5 — Kho hồ sơ, học thói quen, merchant mapping và sở thích nâng cao | Snapshot, goals, câu hỏi theo tác vụ và hint từ receipt hiện có. |
| IL05 — MIP/CP-SAT | LP hai pha hiện có, kiểm lại VND nguyên và reserve. |

Ghi lệnh và kết quả thực tế vào [HANDOFF](../HANDOFF.md). Trạng thái release dựa trên bằng chứng của [release gates](release-gates.md).
