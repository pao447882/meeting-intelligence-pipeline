# Meeting Summary

- **Topic**: Monthly seller-churn analysis for Craftly
- **Key Decisions**: ทดลอง onboarding checklist ใหม่กับผู้ขายกลุ่มเสี่ยงเป็นเวลา 30 วัน
- **Action Items**: Analytics validates cohort definitions; Seller Success owns the pilot

# Evergreen Insights

Retention interventions work best when they target a specific behavior gap rather than treating every inactive seller the same. สำหรับ marketplace สัญญาณก่อนเลิกขายมีค่ากว่าการรอให้ churn เกิดขึ้นแล้วค่อยติดต่อกลับ

# Change Log

- 2026-06-30: เปลี่ยนจาก monthly aggregate report เป็น weekly cohort monitoring
- เพิ่ม owner และ review date ให้ทุก retention experiment

# Data Insight

Craftly's synthetic dataset shows 18% monthly seller churn. Sellers who publish fewer than three listings in their first 14 days have 2.4x higher churn, while completing the onboarding checklist is associated with a 9-point retention lift.

# DA_Work_Metrics

```json
{
  "summary": "ทีมวิเคราะห์นำเสนอ monthly seller-churn ของ Craftly และแยก early-warning cohort ผลหลักคือจำนวน listing ช่วง 14 วันแรกสัมพันธ์กับ churn และนำไปสู่การทดลอง onboarding ใหม่",
  "data_present_start": "02:10",
  "data_present_end": "14:40",
  "notunderstand_cnt": 3,
  "notunderstand_note": "- (05:12) ถามว่า inactive seller ต่างจาก churned seller อย่างไร\n- (08:44) ถามว่า 2.4x ควบคุม seller tenure แล้วหรือยัง\n- (12:05) ถามว่า retention lift เป็น correlation หรือผลจาก experiment",
  "error_cnt": 1,
  "error_note": "- (09:31) แก้ cohort denominator จาก active sellers เป็น newly activated sellers",
  "is_business_lead": 1,
  "business_lead_note": "- อนุมัติ pilot onboarding checklist 30 วัน\n- ให้ Analytics รายงานผลแบบ weekly cohort"
}
```
