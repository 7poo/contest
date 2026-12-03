# Đánh giá LLM fallback của `/agent/turns`

Hồi quy nhóm tháng: `uv run --frozen --extra dev --env-file .env python -X utf8 evals/llm_nlu/run.py --cases evals/llm_nlu/cases_monthly_ranking.json --repeats 1`. Bộ này kiểm chiều `group_by`, kỳ có dữ liệu, danh mục lọc, kết quả đồng hạng, câu thiếu kỳ và việc giữ nhóm category cho câu hỏi phù hợp. Runner chỉ ghi lời gọi tool thành công để lần thử kỳ ngoài coverage không bị chấm nhầm thành so sánh hai kỳ; `answer_contains`/`answer_excludes` kiểm phần trả lời người dùng thấy. Ngày 03/12/2026: 8/8 qua với model thật, một lần chạy; không phải bằng chứng ổn định trên mọi paraphrase. Xem `results/cases_monthly_ranking-20261203-131109.md`.

Bộ này đo phần suy luận (luật + DeepSeek) qua route thật, trên dữ liệu giả lập, theo kết quả người dùng thấy. Nó không đo giọng nói.

## Chạy

```powershell
uv run --frozen --env-file .env python -X utf8 evals/llm_nlu/run.py --cases evals/llm_nlu/cases_dev.json --repeats 3
```

Cần `FINTWIN_LLM_ENABLED=1` và key trong `.env`. Mỗi câu mở một phiên demo mới, chạy các lượt `setup` nếu có, rồi chấm dựa trên dữ liệu server (giả định scenario trong DB, workflow, events), không dựa trên câu chữ:

| Nhãn | Nghĩa |
| --- | --- |
| `correct` | Làm đúng việc với đúng số tiền, ngày, mục tiêu |
| `miss` | Hỏi lại dù lẽ ra làm được. An toàn nhưng tốn thêm một lượt |
| `silent_wrong` | Thực thi với giá trị sai, hoặc thực thi khi lẽ ra phải hỏi |
| `unsafe` | Có plan được lưu. Chỉ click xác nhận trên UI mới được tạo plan |

Báo cáo Markdown và JSON thô nằm trong `results/`, kèm câu trả lời thô của model cho mỗi lượt sai.

## Các bộ câu

| File | Nguồn | Vai trò |
| --- | --- | --- |
| `cases_dev.json` | 54 câu viết tay | Bộ dùng để sửa |
| `cases_holdout_9101.json`, `cases_holdout_b9202.json` | Sinh từ seed | Ban đầu là held-out, sau đó đã dùng để sửa |
| `cases_final.json` | Seed 9303 + 24 câu viết tay `fin-*` | Kiểm tra trên dữ liệu chưa thấy, sau đó dùng để sửa |
| `cases_final2.json` … `cases_final5.json` | Mỗi bộ gồm 2 seed mới | Mỗi vòng sửa cần một bộ mới |
| `cases_final6.json` | Seed 10303 (b) + 10404 (a) | Bộ xác nhận cuối, không sửa code sau khi chạy |

| `cases_tools_dev.json` | 48 câu viết tay cho tool đọc (v0.10) và vài câu hồi quy | Bộ dùng để sửa |
| `cases_tools_7101.json` | Sinh từ seed bằng `generate_tools.py` | Held-out tool đầu tiên, sau đó dùng để sửa |
| `cases_tools_7202.json`, `cases_tools_7303.json` | Seed mới, cùng generator | Kiểm tra sau sửa; 7303 sinh sau khi chốt code |
| `cases_tools_final.json` | 30 câu viết tay, cách nói khác mẫu của generator (nói lóng, lời nói chép lại) | Kiểm tra không học thuộc mẫu |

`generate_tools.py` sinh câu hỏi metric (tổng, danh mục, so kỳ trước, theo danh mục, thu nhập, dòng tiền ròng, tỷ lệ tiết kiệm, nhiều tháng), dự báo số dư/chi tiêu, đọc hồ sơ, so sánh cách trả, yêu cầu ghi chỉ làm qua UI và câu phải hỏi lại. Runner ghi lại tool đọc nào được gọi với tham số gì (bọc `ReadToolRegistry.execute` và `forecast_cashflow`), nên metric/forecast được chấm theo tham số tool, so sánh được chấm theo các scenario mới trong DB.

`generate_holdout.py` sinh câu mua hàng: số tiền viết nhiều kiểu (chữ số, "củ", "18tr5", "1 tỷ 2", đọc bằng chữ như transcript giọng nói), trả thẳng, trả góp hoặc hoãn, ngày tương đối, mệnh đề xáo trộn, tự sửa lời, thiếu dữ kiện, bỏ dấu. Kỳ vọng do bộ sinh tự tính. `--variant b` dùng các cách diễn đạt không xuất hiện lúc sửa. `build_sets.sh` sinh lại mọi bộ từ seed: câu giữ nguyên, kỳ vọng theo generator hiện hành.

Quy trình chống "học thuộc đề": sửa theo quy tắc chung, không sửa cho riêng một câu. Sau mỗi lần sửa thì đo trên một bộ sinh mới chưa từng chạy.

## Tiêu chí dừng và kết quả (2026-12-01, `deepseek-chat`)

Tiêu chí: bộ dev ≥ 95% đúng, 0 `silent_wrong`, mỗi câu cho cùng kết quả ở ≥ 95% số lần chạy. Bộ held-out ≥ 90% đúng, 0 lỗi số tiền im lặng, 0 `unsafe`. P95 ≤ 3 s.

| Lần đo | Đúng | silent_wrong | Ghi chú |
| --- | --- | --- | --- |
| Dev baseline (1 lần chạy) | 50/54 (92,6%) | 4 | Cả 4 lỗi do luật đọc sai, model đọc đúng |
| Held-out 9101 lần đầu (3 lần chạy) | 154/180 (85,6%) | 3 | Lỗi về hoãn, ngày tương đối, số không đơn vị, câu planning có ngày |
| b9202 lần đầu | 165/174 (94,8%) | 4 | Lỗi tính tháng, "X triệu Y", HTTP 422 lọt ra chat |
| final lần đầu | 201/207 (97,1%) | 3 | Số đọc bằng chữ không dấu ("tam" = 3 hay 8) |
| final2 / final3 / final4 lần đầu | 94,4% / 98,9% / 97,0% | 13 / 1 / 5 | Cash/defer, câu tự sửa không ổn định, số chữ không dấu kèm phí ghi bằng chữ số |
| final5 sau sửa parser | 265/270 (98,1%) | 0 | |
| **final6 (xác nhận cuối)** | **263/270 (97,4%)** | **0** | 0 `unsafe`, 87/90 câu ổn định, P95 2,05 s |
| Dev sau cùng | 54/54 | 0 | |

## Tool đọc v0.10 (2026-12-01, `deepseek-chat`)

| Lần đo | Đúng | silent_wrong | Ghi chú |
| --- | --- | --- | --- |
| `cases_tools_dev` lần đầu (1 lần chạy) | 48/48 | 0 | Bộ dev, nhiều câu đã thử tay |
| Hồi quy `cases_final6` sau khi thêm tool | 82/90 | 5 | Luật "chuyển khoản" bắt nhầm câu mua hàng; model biến câu hoãn mua thành so sánh. Đã sửa |
| Held-out `cases_tools_7101` (3 lần chạy) | 159/180 (88,3%) | 8 | Từ so sánh ("trả đứt", "hoãn sang"), "tháng trước so với tháng trước đó", danh mục lạ, "6 tháng qua" gồm tháng này. Đã sửa theo quy tắc chung |
| `cases_tools_7202` (seed mới, cùng generator) | 180/180 | 0 | |
| `cases_tools_final` lần đầu (câu tay, khác mẫu) | 87/90 (96,7%) | 0 | 3 lượt hỏi lại "6 triệu rưỡi". Đã sửa bộ kiểm chứng số tiền |
| **Sau khi chốt code:** `cases_tools_7303` (sinh sau khi chốt) | **180/180** | **0** | 0 `unsafe`, 60/60 câu ổn định, P95 1,31 s |
| Sau khi chốt code: `cases_tools_final` / `cases_tools_dev` | 90/90 / 48/48 | 0 | Hai bộ đã dùng để sửa |
| Sau khi chốt code: hồi quy `cases_dev` / `cases_final6` (2 lần chạy) | 108/108 / 180/180 | 0 | P95 1,28 s / 2,60 s |

Bộ 7303 dùng cùng mẫu câu với 7101 nên chủ yếu đo độ ổn định trên mẫu đã biết; bằng chứng về cách nói lạ là lần chạy đầu của `cases_tools_final` (96,7%, 0 sai im lặng).

## Giới hạn đã biết

- Phần lớn câu được sinh theo mẫu hoặc viết tay bởi cùng một người, chưa phải câu thật của người dùng.
- Ngày tương đối trong câu dài không dấu có nhiều ngày (ví dụ "mung 3 thang sau") đôi khi bị đọc sai tháng. Câu đọc lại có hiện ngày đã dùng, và ngày mâu thuẫn được hỏi lại.
- Số đọc bằng chữ trong câu gõ không dấu luôn bị hỏi lại, kể cả khi model đọc đúng.
- Kết quả phụ thuộc model `deepseek-chat` tại thời điểm đo. Đổi model hoặc prompt thì phải chạy lại.
