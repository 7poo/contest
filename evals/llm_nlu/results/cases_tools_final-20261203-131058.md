# LLM NLU eval — cases_tools_final-20261203-131058

Model `deepseek-chat`, 1 lần chạy × 30 câu = 30 lượt.

| Chỉ số | Giá trị |
| --- | --- |
| correct | 27 (90.0%) |
| miss | 2 |
| silent_wrong | 1 |
| unsafe | 0 |
| Câu cho cùng kết quả mọi lần | 30/30 |
| Độ trễ P50 / P95 (mọi lượt) | 1.24 s / 1.60 s |
| Độ trễ P50 lượt có gọi model | 1.25 s |
| Tỉ lệ lượt có gọi model | 90% |

## Lượt không đúng

- run 1 `tf-16` **miss**: expected profile, got None  
  câu: “Quỹ khẩn cấp với quỹ du lịch của mình đang được bao nhiêu rồi”  
  model: `[{"intent": "profile_overview", "horizon_date": null, "month": null, "month_to": null, "metric": null, "category": null, "compare_previous": false, "breakdown": false, "group_by": null, "ranking": null, "options": null, "defer_date": null, "ui_action": null, "focus": "funds", "direction": null, "tar`
- run 1 `tf-20` **miss**: expected compare, got None  
  câu: “so giúp mình 2 phương án cho cái macbook 42 triệu: góp 6 tháng 0 đồng phí với trả hết luôn”  
  model: `[{"intent": "compare_payment", "horizon_date": null, "month": null, "month_to": null, "metric": null, "category": null, "compare_previous": false, "breakdown": false, "group_by": null, "ranking": null, "options": ["cash", "installment"], "defer_date": null, "ui_action": null, "focus": null, "directi`
- run 1 `tf-30` **silent_wrong**: acted as metric where it should ask  
  câu: “Chi tiêu năm 2024 của mình là bao nhiêu”  
  model: `[{"intent": "metric", "horizon_date": null, "month": "2024-01", "month_to": "2024-12", "metric": "expense", "category": null, "compare_previous": false, "breakdown": false, "group_by": null, "ranking": null, "options": null, "defer_date": null, "ui_action": null, "focus": null, "direction": null, "t`
