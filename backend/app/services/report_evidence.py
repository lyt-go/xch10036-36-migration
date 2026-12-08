"""报告证据领域服务：证据记录可分辨新旧，缺原值显示缺证，签认后供归档使用。"""
from __future__ import annotations

from datetime import date

from app.services.base import BaseModuleService
from app.services.domain import evidence_value_state, update_module_entry
from app.store import store


class ReportEvidenceService(BaseModuleService):
    MODULE = "report_evidence"
    ENTITY = "证据记录"
    OPERATION_TERM = "签认证据"
    ACTION_HOLD = None
    LIST_FIELDS = ["证据编号", "报告编号", "来源模块", "来源编号", "证据类别", "温度值",
                   "预测概率", "取值状态", "新旧标记", "工程证据", "确认人", "当时结论", "备注说明"]
    REQUIRED_FIELDS = ["证据编号", "报告编号", "来源编号"]
    STATUS_ORDER = ["待确认", "已确认", "已签认", "已封存"]
    ACTION_RULES = {"签认证据": "已签认"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values):
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        if not entry.get("新旧标记"):
            entry["新旧标记"] = "新-登记"
        if not entry.get("工程证据"):
            entry["工程证据"] = "否"
        if not entry.get("确认人"):
            entry["确认人"] = ""
        entry["取值状态"] = evidence_value_state(
            entry.get("证据类别", ""), entry.get("温度值", ""), entry.get("预测概率", ""))
        return entry, missing

    def run_action(self, entry_id, action, operator=None, params=None):
        if action == "签认证据":
            return self._sign(entry_id, operator)
        return super().run_action(entry_id, action, operator=operator, params=params)

    def _sign(self, entry_id, operator):
        """审核人签认证据：缺证的证据须先补证，签认结果同步落到归档清单。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") in ("已签认", "已封存"):
                return dict(entry), f"证据{entry['证据编号']}此前已签认"
            if entry.get("取值状态") != "有原值":
                return None, f"证据{entry['证据编号']}缺证，需先补证再签认"
            signer = operator or "审核人"
            entry["status"] = "已签认"
            entry["签认人"] = signer
            entry["签认时间"] = date.today().isoformat()
            snapshot = dict(entry)
        case = store.find_by_field("report_archive", "报告编号", snapshot["报告编号"])
        if case:
            update_module_entry(
                "report_archive", case["id"],
                {"签认结果": f"证据{snapshot['证据编号']}经{signer}签认"})
        return snapshot, f"证据{snapshot['证据编号']}已签认，签认结果已落到归档清单"
