"""报告归档查询 API：证据记录、归档办件、封存回执与人工确认追踪。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services.domain import receipt_pending_materials
from app.store import store

router = APIRouter(prefix="/api/archive", tags=["报告归档"])


@router.get("/report/{report_no}/evidence")
def report_evidence_list(report_no: str) -> dict[str, Any]:
    """原报告的证据记录：来源号、当时结论与本次确证的对应关系继续可查。"""
    report = store.find_by_field("report_generate", "报告编号", report_no)
    if not report:
        raise HTTPException(status_code=404, detail=f"报告 '{report_no}' 不存在")
    evidence = [e for e in store.rows("report_evidence")
                if e.get("报告编号") == report_no]
    return {
        "report": {
            "报告编号": report.get("报告编号"),
            "对应桥梁": report.get("对应桥梁"),
            "status": report.get("status"),
        },
        "evidence": evidence,
        "total": len(evidence),
        "缺证": sum(1 for e in evidence if e.get("取值状态") == "缺证"),
        "已确证": sum(1 for e in evidence if e.get("工程证据") == "是"),
    }


@router.get("/case/{archive_no}")
def archive_case_detail(archive_no: str) -> dict[str, Any]:
    """归档办件详情：含封存回执是否生效与签认结果。"""
    case = store.find_by_field("report_archive", "归档号", archive_no)
    if not case:
        raise HTTPException(status_code=404, detail=f"归档办件 '{archive_no}' 不存在")
    evidence = [e for e in store.rows("report_evidence")
                if e.get("报告编号") == case.get("报告编号")]
    return {
        "case": case,
        "回执是否生效": case.get("回执状态") == "生效",
        "evidence": evidence,
    }


@router.get("/receipt/{receipt_no}")
def archive_receipt(receipt_no: str) -> dict[str, Any]:
    """按封存回执查原办件：旧归档受理后查清回执，并接续未办完的材料。"""
    result = receipt_pending_materials(receipt_no)
    if result is None:
        raise HTTPException(status_code=404, detail=f"封存回执 '{receipt_no}' 不存在")
    return result


@router.get("/predict/{predict_no}/confirmation")
def predict_confirmation(predict_no: str) -> dict[str, Any]:
    """损伤预测查到哪一次人工确认生效，未确认的附件只能查来源。"""
    prediction = store.find_by_field("damage_predict", "预测编号", predict_no)
    if not prediction:
        raise HTTPException(status_code=404, detail=f"预测结果 '{predict_no}' 不存在")
    attachments = [a for a in store.rows("evidence_attachment")
                   if a.get("预测编号") == predict_no]
    return {
        "prediction": {
            "预测编号": prediction.get("预测编号"),
            "预测模型": prediction.get("预测模型"),
            "status": prediction.get("status"),
        },
        "确认记录": prediction.get("确认记录", ""),
        "confirmed_attachments": [a for a in attachments if a.get("分析员确认") == "是"],
        "source_only_attachments": [a for a in attachments if a.get("分析员确认") != "是"],
    }
