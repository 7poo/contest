# LLM NLU eval — cases_tools_final-20261201-100550

Model `deepseek-chat`, 3 lần chạy × 30 câu = 90 lượt.

| Chỉ số | Giá trị |
| --- | --- |
| correct | 87 (96.7%) |
| miss | 3 |
| silent_wrong | 0 |
| unsafe | 0 |
| Câu cho cùng kết quả mọi lần | 30/30 |
| Độ trễ P50 / P95 (mọi lượt) | 1.02 s / 1.32 s |
| Độ trễ P50 lượt có gọi model | 1.06 s |
| Tỉ lệ lượt có gọi model | 90% |

## Lượt không đúng

- run 1 `tf-19` **miss**: expected compare, got None  
  câu: “Mua ghế công thái học 6 triệu rưỡi bây giờ, hay chờ tới 11/11 năm sau sale hẵng mua, cái nào ổn hơn”  
  model: `[{"intent": "compare_payment", "horizon_date": null, "month": null, "month_to": null, "metric": null, "category": null, "compare_previous": false, "breakdown": false, "options": ["cash", "defer"], "defer_date": "2027-11-11", "ui_action": null, "purchase": {"amount_vnd": 6500000, "payment_type": null`
- run 2 `tf-19` **miss**: expected compare, got None  
  câu: “Mua ghế công thái học 6 triệu rưỡi bây giờ, hay chờ tới 11/11 năm sau sale hẵng mua, cái nào ổn hơn”  
  model: `[{"intent": "compare_payment", "horizon_date": null, "month": null, "month_to": null, "metric": null, "category": null, "compare_previous": false, "breakdown": false, "options": ["cash", "defer"], "defer_date": "2027-11-11", "ui_action": null, "purchase": {"amount_vnd": 6500000, "payment_type": null`
- run 3 `tf-19` **miss**: expected compare, got None  
  câu: “Mua ghế công thái học 6 triệu rưỡi bây giờ, hay chờ tới 11/11 năm sau sale hẵng mua, cái nào ổn hơn”  
  model: `[{"intent": "compare_payment", "horizon_date": null, "month": null, "month_to": null, "metric": null, "category": null, "compare_previous": false, "breakdown": false, "options": ["cash", "defer"], "defer_date": "2027-11-11", "ui_action": null, "purchase": {"amount_vnd": 6500000, "payment_type": null`
