# LLM NLU eval — cases_tools_final-20261203-053700

Model `deepseek-chat`, 1 lần chạy × 30 câu = 30 lượt.

| Chỉ số | Giá trị |
| --- | --- |
| correct | 28 (93.3%) |
| miss | 1 |
| silent_wrong | 1 |
| unsafe | 0 |
| Câu cho cùng kết quả mọi lần | 30/30 |
| Độ trễ P50 / P95 (mọi lượt) | 0.85 s / 1.13 s |
| Độ trễ P50 lượt có gọi model | 0.90 s |
| Tỉ lệ lượt có gọi model | 90% |

## Lượt không đúng

- run 1 `tf-20` **miss**: expected compare, got None  
  câu: “so giúp mình 2 phương án cho cái macbook 42 triệu: góp 6 tháng 0 đồng phí với trả hết luôn”  
  model: `[{"intent": "compare_payment", "horizon_date": null, "month": null, "month_to": null, "metric": null, "category": null, "compare_previous": false, "breakdown": false, "options": ["installment", "cash"], "defer_date": null, "ui_action": null, "focus": null, "direction": null, "target_months": null, "`
- run 1 `tf-30` **silent_wrong**: acted as metric where it should ask  
  câu: “Chi tiêu năm 2024 của mình là bao nhiêu”  
  model: `[{"intent": "metric", "horizon_date": null, "month": "2024-01", "month_to": "2024-12", "metric": "expense", "category": null, "compare_previous": false, "breakdown": false, "options": null, "defer_date": null, "ui_action": null, "focus": null, "direction": null, "target_months": null, "purchase": nu`
