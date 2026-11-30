# Đánh giá LLM fallback của `/agent/turns`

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

## Giới hạn đã biết

- Phần lớn câu được sinh theo mẫu hoặc viết tay bởi cùng một người, chưa phải câu thật của người dùng.
- Ngày tương đối trong câu dài không dấu có nhiều ngày (ví dụ "mung 3 thang sau") đôi khi bị đọc sai tháng. Câu đọc lại có hiện ngày đã dùng, và ngày mâu thuẫn được hỏi lại.
- Số đọc bằng chữ trong câu gõ không dấu luôn bị hỏi lại, kể cả khi model đọc đúng.
- Kết quả phụ thuộc model `deepseek-chat` tại thời điểm đo. Đổi model hoặc prompt thì phải chạy lại.
